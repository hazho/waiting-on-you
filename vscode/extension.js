'use strict';
// Waiting On You for VS Code: what your AI coding agents wait on you for, in which session, of which project.
//
// Plain JavaScript, no dependencies, no build step. It reads the store that waiting_on_you.py and the
// agent hooks write (default ~/.waiting-on-you). The store rules live in model.js (shared with the tests).
// Writes (Done, Dismiss, Undo) move item files, as the CLI does: nothing is deleted.

const vscode = require('vscode');
const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');
const m = require('./model');

const KIND_ICON = { decision: 'question', approval: 'pass', answer: 'comment', action: 'tools', review: 'eye' };
const KIND_HELP = {
  decision: 'choose between options',
  approval: 'say yes or no',
  answer: 'answer a question',
  action: 'do a step only you can do (a key, a login, a click)',
  review: 'read a change or a document',
};
const STATE_ICON = { permission: 'warning', waiting: 'comment-discussion', working: 'sync', closed: 'circle-slash', none: 'inbox' };
const STATE_TEXT = { permission: 'needs permission', waiting: 'idle', working: 'working', closed: 'closed', none: '' };
const TOOL_TEXT = { 'claude-code': 'Claude Code', codex: 'Codex' };
const RESUME = { 'claude-code': (id) => `claude --resume ${id}`, codex: (id) => `codex resume ${id}` };
const SCHEME = 'waiting-on-you';
const WIN = process.platform === 'win32';
const REPO = 'https://github.com/hazho/waiting-on-you';
const TREE_STATE = { view: null, known: null };

function setting(name, fallback) {
  const v = vscode.workspace.getConfiguration('waitingOnYou').get(name);
  return v === undefined || v === null || v === '' ? fallback : v;
}
function storeHome() { return setting('home', m.defaultHome()); }
function sessionTitle(s) { return `${s.label || '?'}${s.title ? `: ${s.title}` : ''}`; }
function toolOf(s) { return s.tool || 'claude-code'; }

// ------------------------------------------------------------------ appearance (settings waitingOnYou.style.* and .layout)

const NODE_SCHEME = 'waiting-on-you-node';
const COLLAPSE = vscode.TreeItemCollapsibleState;

function style(layer, key, fallback) { return setting(`style.${layer}.${key}`, fallback); }

const ICON_THEME_IDS = { folder: 'symbol-folder', file: 'symbol-file' };

function themeIcon(name, color) {
  const c = m.colorId(color);
  const id = ICON_THEME_IDS[name] || name || 'circle-outline';
  return new vscode.ThemeIcon(id, c ? new vscode.ThemeColor(c) : undefined);
}

// The label colour and the badge come from a FileDecoration on a node URI. The URI carries both
// values, so the provider keeps no state, and VS Code asks again whenever a value changes.
function decorate(ti, kind, id, color, badge) {
  const c = m.colorId(color);
  if (!c && !badge) return;
  const q = new URLSearchParams();
  if (c) q.set('color', c);
  if (badge) q.set('badge', badge);
  ti.resourceUri = vscode.Uri.from({ scheme: NODE_SCHEME, path: `/${kind}/${encodeURIComponent(id)}`, query: q.toString() });
}

class NodeDecorations {
  provideFileDecoration(uri) {
    if (uri.scheme !== NODE_SCHEME) return undefined;
    const q = new URLSearchParams(uri.query);
    const color = q.get('color');
    return new vscode.FileDecoration(q.get('badge') || undefined, undefined, color ? new vscode.ThemeColor(color) : undefined);
  }
}

function labelOf(text, emphasis) {
  return emphasis ? { label: text, highlights: [[0, text.length]] } : text;
}

// ------------------------------------------------------------------ tree: waiting on you

function sessionTooltip(s, state) {
  const md = new vscode.MarkdownString(undefined, true);
  md.appendMarkdown(`**${sessionTitle(s)}**\n\n`);
  md.appendMarkdown(`$(${STATE_ICON[state] || 'circle-outline'}) ${STATE_TEXT[state] || state} since ${m.age(s.since)} · ${TOOL_TEXT[toolOf(s)] || toolOf(s)} · ${s.project || '?'} · \`${m.cleanPath(s.cwd || '')}\`\n\n`);
  if (state === 'permission' && s.permission) md.appendMarkdown(`**Permission:** ${s.permission}\n\n`);
  if (s.last_message) md.appendMarkdown(`---\n\n${s.last_message.slice(0, 1500)}${s.last_message.length > 1500 ? ' ...' : ''}`);
  return md;
}

function itemTooltip(it) {
  const md = new vscode.MarkdownString(undefined, true);
  md.appendMarkdown(`**${it.title}**\n\n*${it.kind}*: ${KIND_HELP[it.kind] || ''} · added ${m.age(it.created)} ago by ${it.by || 'agent'}`);
  if (it.refs && it.refs.length) md.appendMarkdown(` · ${it.refs.join(', ')}`);
  itemExtraTooltip(md, it);
  if (it.detail) md.appendMarkdown(`\n\n---\n\n${it.detail.slice(0, 1500)}`);
  return md;
}

function projectNode(p) {
  const values = { name: p.name, count: p.count, root: m.cleanPath(p.root) };
  const color = style('project', 'color', 'waitingOnYou.projectForeground');
  const text = m.fillTemplate(style('project', 'label', '{name}'), values) || p.name;
  const ti = new vscode.TreeItem(labelOf(text, style('project', 'emphasis', false)),
    style('project', 'expanded', true) ? COLLAPSE.Expanded : COLLAPSE.Collapsed);
  ti.id = `project:${p.name}`;
  ti.description = p.count ? m.fillTemplate(style('project', 'description', '{count} waiting'), values) : '';
  ti.tooltip = `${p.name} · ${m.cleanPath(p.root)}${p.count ? ` · ${p.count} waiting on you` : ''}`;
  ti.iconPath = themeIcon(style('project', 'icon', 'folder-library'), color);
  decorate(ti, 'project', p.name, color, style('project', 'badge', true) && p.count ? m.badgeText(p.count) : '');
  ti.contextValue = 'project';
  return { kind: 'project', p, treeItem: ti };
}

// where: 'tree' (under its project), 'project' (projects > needs) or 'flat' (one list)
function sessionNode(p, e, where = 'tree') {
  const s = e.session;
  const tool = s.id && toolOf(s) !== 'claude-code' ? ` · ${TOOL_TEXT[toolOf(s)] || toolOf(s)}` : '';
  const values = {
    label: s.label || '?', title: s.title || '', state: STATE_TEXT[e.state] || e.state, age: m.age(s.since),
    tool, count: e.items.length, project: p.name,
  };
  const permission = e.state === 'permission';
  const color = permission ? 'waitingOnYou.permissionForeground' : style('session', 'color', '');
  const text = m.fillTemplate(style('session', 'label', '{label}: {title}'), values) || values.label;
  const nested = where === 'tree' && e.items.length;
  const ti = new vscode.TreeItem(text, nested ? COLLAPSE.Expanded : COLLAPSE.None);
  ti.id = `session:${s.id || `none:${p.name}`}`;
  let description = e.state === 'none' ? '' : m.fillTemplate(style('session', 'description', '{state} {age}{tool}'), values);
  if (where === 'flat') description = m.fillTemplate('{d} · {project}', { d: description, project: p.name });
  const folder = e.folder ? folderDefs().find((f) => f.id === e.folder) : null;
  const mark = folder ? `${e.back ? 'back from ' : ''}${folder.name}` : '';
  const told = e.decisions ? `${e.decisions} to tell the agent` : '';
  ti.description = [description, mark, told].filter(Boolean).join(' · ');
  ti.iconPath = themeIcon(STATE_ICON[e.state] || 'circle-outline', color);
  decorate(ti, 'session', s.id || `none:${p.name}`, color, '');
  ti.contextValue = !s.id ? 'orphan' : (folder ? 'session-in-folder' : 'session');
  const node = { kind: 'session', p, e, treeItem: ti };
  if (s.id) {
    ti.tooltip = sessionTooltip(s, e.state);
    ti.command = { command: 'waitingOnYou.showSession', title: 'Show session', arguments: [node] };
  }
  return node;
}

function itemNode(p, e, it, where = 'tree') {
  const icons = { ...KIND_ICON, ...(style('need', 'icons', {}) || {}) };
  const values = {
    title: it.title || '(no title)', kind: it.kind, age: m.age(it.created), key: it.key || it.id,
    refs: (it.refs || []).join(', '), session: e.session.label || 'no session', project: p.name,
  };
  const color = needColor(it);
  const text = m.fillTemplate(style('need', 'label', '{title}'), values) || values.title;
  const ti = new vscode.TreeItem(text, COLLAPSE.None);
  ti.id = `item:${it.id}`;
  const template = style('need', 'description', '{kind} · {age}');
  let description = m.fillTemplate(template, values);
  if (where === 'project' && !template.includes('{session}')) description = m.fillTemplate('{d} · {session}', { d: description, session: values.session });
  if (where === 'flat' && !template.includes('{project}')) description = m.fillTemplate('{d} · {project} / {session}', { d: description, project: p.name, session: values.session });
  ti.description = [description, needMarks(it)].filter(Boolean).join(' · ');
  ti.iconPath = themeIcon(icons[it.kind] || 'circle-outline', color);
  decorate(ti, 'need', it.id, color, '');
  // item, item-refs, item-options, item-refs-options: the menus offer Open link and Choose an option by these
  ti.contextValue = `item${it.refs && it.refs.length ? '-refs' : ''}${m.itemOptions(it).length ? '-options' : ''}`;
  ti.tooltip = itemTooltip(it);
  const node = { kind: 'item', p, e, it, treeItem: ti };
  ti.command = { command: 'waitingOnYou.showItem', title: 'Show need', arguments: [node] };
  return node;
}

// A project's sessions and needs as one list: sessions on a permission prompt, then every need.
// The "Add project docs" reminder: a tip row under its project; it does not count as waiting.
function reminderNode(p, r, where = 'tree') {
  const ti = new vscode.TreeItem(r.title, COLLAPSE.None);
  ti.id = `reminder:${r.id}`;
  ti.description = where === 'flat' ? `tip · ${p.name}` : 'tip · not counted';
  ti.iconPath = themeIcon('lightbulb', 'charts.yellow');
  ti.tooltip = `${p.name} has no project docs set up, so the Project Docs section has nothing to list for it.\n`
    + 'Click: ask the agent, set them up yourself, or turn this reminder off for this project.';
  ti.contextValue = 'docs-reminder';
  const node = { kind: 'reminder', p, r, treeItem: ti };
  ti.command = { command: 'waitingOnYou.docsReminder', title: 'Add project docs', arguments: [node] };
  return node;
}

function flatChildren(p, where) {
  const out = (p.reminders || []).map((r) => reminderNode(p, r, where));
  for (const e of p.sessions) if (e.state === 'permission' || e.back) out.push(sessionNode(p, e, where));
  for (const e of p.sessions) for (const it of e.items) out.push(itemNode(p, e, it, where));
  return out;
}

class NeedsProvider {
  constructor(state) {
    this.state = state;
    this.emitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.emitter.event;
  }
  fire() { this.emitter.fire(undefined); }
  getTreeItem(node) { return node.treeItem; }
  getChildren(node) {
    const view = this.state.view;
    if (!view || !view.known) return []; // nothing recorded yet: the welcome text shows
    const layout = setting('layout', 'projects/sessions/needs');
    if (!node) {
      let top;
      if (!view.projects.length) {
        const ti = new vscode.TreeItem('Nothing waits on you');
        ti.iconPath = new vscode.ThemeIcon('check');
        top = [{ kind: 'empty', treeItem: ti }];
      } else if (layout === 'needs') {
        top = view.projects.flatMap((p) => flatChildren(p, 'flat'));
      } else {
        top = view.projects.map(projectNode);
      }
      return top;
    }
    if (node.kind === 'project') {
      if (layout === 'projects/needs') return flatChildren(node.p, 'project');
      return (node.p.reminders || []).map((r) => reminderNode(node.p, r)).concat(node.p.sessions.map((e) => sessionNode(node.p, e)));
    }
    if (node.kind === 'session' && layout === 'projects/sessions/needs') return node.e.items.map((it) => itemNode(node.p, node.e, it));
    return [];
  }
}

// ------------------------------------------------------------------ folders: marks on needs, the Folders view, actions

function folderDefs() { return (TREE_STATE.view && TREE_STATE.view.folderDefs) || m.loadFolders(m.readJson(path.join(storeHome(), 'config.json')) || {}); }

function folderValues(it, folderId) { return ((it.fields || {})[folderId]) || {}; }

function valuesText(folder, values) {
  return (folder.fields || []).filter((f) => values[f.key] !== undefined && values[f.key] !== '')
    .map((f) => (f.type === 'date' && folder.until === f.key ? `until ${values[f.key]}` : String(values[f.key]))).join(' · ');
}

// Short marks after a need in the main tree: back from Delayed, its folder, priority, due date, blocked.
function needMarks(it) {
  const flags = it._flags || {};
  const defs = new Map(folderDefs().map((f) => [f.id, f]));
  const marks = [];
  if (flags.back) marks.push(`back from ${(defs.get(it.folder) || {}).name || it.folder}`);
  else if (flags.folder) marks.push((defs.get(flags.folder) || {}).name || flags.folder);
  if (it.priority && it.priority !== 'normal') marks.push(it.priority);
  if (it.due) marks.push(flags.overdue ? `overdue ${it.due}` : `due ${it.due}`);
  if (flags.blocked_by && flags.blocked_by.length) marks.push('blocked');
  const options = m.itemOptions(it);
  if (options.length) marks.push(m.itemDefault(it) ? `default: ${m.itemDefault(it)}` : `${options.length} options`);
  return marks.join(' · ');
}

// A need's options for a tooltip or a preview, the default marked.
function optionsMarkdown(it) {
  const def = m.itemDefault(it);
  return m.itemOptions(it).map((o) => (o === def ? `**${o}** (default)` : o)).join(' · ');
}

// Colour of a need: the user's need colour, else red when overdue, else its folder's colour.
function needColor(it) {
  const own = style('need', 'color', '');
  if (own) return own;
  const flags = it._flags || {};
  if (flags.overdue) return 'errorForeground';
  const folder = folderDefs().find((f) => f.id === (flags.folder || it.folder));
  return folder ? folder.color : '';
}

function itemExtraTooltip(md, it) {
  const defs = folderDefs();
  const folder = defs.find((f) => f.id === m.folderOf(it));
  if (folder) {
    md.appendMarkdown(`\n\n**${folder.name}**`);
    const values = folderValues(it, folder.id);
    for (const f of folder.fields || []) if (values[f.key] !== undefined && values[f.key] !== '') md.appendMarkdown(` · ${f.label || f.key}: ${values[f.key]}`);
  }
  const extra = [];
  if (it.priority && it.priority !== 'normal') extra.push(`priority ${it.priority}`);
  if (it.due) extra.push(`due ${it.due}`);
  if (it.depends_on && it.depends_on.length) extra.push(`depends on ${it.depends_on.join(', ')}`);
  if (it.related_to && it.related_to.length) extra.push(`related to ${it.related_to.join(', ')}`);
  if (it._flags && it._flags.blocked_by && it._flags.blocked_by.length) extra.push(`**blocked by ${it._flags.blocked_by.join(', ')}**`);
  if (extra.length) md.appendMarkdown(`\n\n${extra.join(' · ')}`);
  if (m.itemOptions(it).length) md.appendMarkdown(`\n\nOptions: ${optionsMarkdown(it)}`);
  const words = m.choiceWords(it.choice);
  if (words) md.appendMarkdown(`\n\nChoice: ${words}`);
}

// The Folders (categories) section: one row per folder, each with its needs.
class FoldersProvider {
  constructor(state) {
    this.state = state;
    this.emitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.emitter.event;
  }
  fire() { this.emitter.fire(undefined); }
  getTreeItem(node) { return node.treeItem; }
  getChildren(node) {
    const view = this.state.view;
    if (!view) return [];
    if (!node) return folderNodes(view);
    if (node.kind === 'folder') return folderChildren(node.folder);
    return [];
  }
}

function folderNodes(view) {
  const counts = new Map((view.folders || []).map((f) => [f.id, f]));
  return (view.folderDefs || []).map((f) => {
    const c = counts.get(f.id) || { count: 0, back: 0, sessions: 0 };
    const ti = new vscode.TreeItem(f.name, c.count || c.sessions ? COLLAPSE.Collapsed : COLLAPSE.None);
    ti.id = `folder:${f.id}`;
    ti.description = [c.count ? `${c.count}` : '', c.back ? `${c.back} back` : '',
      c.sessions ? `${c.sessions} session${c.sessions === 1 ? '' : 's'}` : '',
      f.resolves ? 'resolved' : (f.until ? `until ${f.until}` : (f.counts === false ? 'not counted' : ''))].filter(Boolean).join(' · ');
    ti.iconPath = themeIcon(f.icon || 'folder', f.color);
    decorate(ti, 'folder', f.id, f.color, '');
    const links = ['depends_on', 'related_to'].filter((k) => (f[k] || []).length).map((k) => `${k.replace('_', ' ')} ${f[k].join(', ')}`);
    ti.tooltip = [f.description, (f.fields || []).map((x) => `${x.label || x.key} (${x.type}${x.required ? ', required' : ''})`).join(', '), ...links].filter(Boolean).join('\n');
    ti.contextValue = f.builtin ? 'folder-builtin' : 'folder';
    return { kind: 'folder', folder: f, treeItem: ti };
  });
}

function folderChildren(folder) {
  let result;
  try { result = m.folderItems(storeHome(), folder.id); } catch { return []; }
  return folderSessionNodes(folder).concat(result.items.slice(0, 200).map((it) => {
    const ti = new vscode.TreeItem(it.title || '(no title)', COLLAPSE.None);
    ti.id = `fitem:${folder.id}:${it.id}`;
    ti.description = [valuesText(folder, folderValues(it, folder.id)), m.choiceWords(it.choice), it.project].filter(Boolean).join(' · ');
    ti.iconPath = themeIcon(KIND_ICON[it.kind] || 'circle-outline', folder.color);
    ti.tooltip = itemTooltip(it);
    ti.contextValue = it.status && it.status !== 'open' ? 'fitem-resolved' : (m.itemOptions(it).length ? 'fitem-options' : 'fitem');
    const n = { kind: 'item', p: { name: it.project, conf: findConf(it.project) }, e: { session: { id: it.session || '', label: '' } }, it, treeItem: ti };
    ti.command = { command: 'waitingOnYou.showItem', title: 'Show need', arguments: [n] };
    return n;
  }));
}

// The Folders view lists the sessions put in a folder (with "Add session to folder..."), above its needs.
function folderSessionNodes(folder) {
  const home = storeHome();
  let records;
  try { records = m.folderSessions(home, folder.id); } catch { return []; }
  return records.slice(0, 100).map((r) => {
    const s = m.readJson(path.join(home, 'sessions', `${m.safeName(r.session)}.json`)) || { id: r.session, label: '?', title: '' };
    const state = m.effectiveState(s);
    const ti = new vscode.TreeItem(sessionTitle(s), COLLAPSE.None);
    ti.id = `fsession:${folder.id}:${r.session}`;
    ti.description = ['session', valuesText(folder, (r.fields || {})[folder.id] || {}), s.project].filter(Boolean).join(' · ');
    ti.iconPath = themeIcon('comment-discussion', folder.color);
    const md = sessionTooltip(s, state);
    if (r.note) md.appendMarkdown(`\n\n**Note:** ${r.note}`);
    ti.tooltip = md;
    ti.contextValue = 'fsession';
    const node = { kind: 'fsession', folder, record: r, p: { name: s.project || '?' }, e: { session: s, state, items: [] }, treeItem: ti };
    ti.command = { command: 'waitingOnYou.showSession', title: 'Show session', arguments: [node] };
    return node;
  });
}

// ------------------------------------------------------------------ the folder form

const SEPARATOR = vscode.QuickPickItemKind ? vscode.QuickPickItemKind.Separator : undefined;

function shownValue(v, empty = '(empty)') {
  if (v === undefined || v === null || v === '' || (Array.isArray(v) && !v.length)) return empty;
  return Array.isArray(v) ? v.join(', ') : String(v);
}

function dueCheck(text) {
  const t = text.trim().toLowerCase();
  if (!t || t === 'none') return undefined;
  try { m.parseDate(text); return undefined; } catch (err) { return err.message; }
}

// One field of a folder: picked from its choices, else typed (checked while typing). Undefined: stepped back.
async function askField(folder, f, current) {
  const label = `${folder.name}: ${f.label || f.key}${f.required ? '' : ' (optional)'}`;
  if (f.type === 'choice') {
    const items = (f.choices || []).map((c) => ({ label: c, description: c === current ? '(now)' : '' }));
    if (!f.required) items.unshift({ label: '', description: '(none)' });
    const pick = await vscode.window.showQuickPick(items, { placeHolder: label });
    return pick ? pick.label : undefined;
  }
  return vscode.window.showInputBox({
    prompt: label,
    value: current !== undefined && current !== null ? String(current) : '',
    placeHolder: f.type === 'date' ? 'YYYY-MM-DD, tomorrow, 3d, 2w' : '',
    validateInput: (text) => {
      if (f.required && !text.trim()) return `${f.label || f.key} is required`;
      try { m.parseField(f, text); return undefined; } catch (err) { return err.message; }
    },
  });
}

// A folder to move to; inbox: offer "Inbox" (out of every folder); exclude: the folder it is in now.
async function pickFolder(title, { inbox = true, exclude = '' } = {}) {
  const items = inbox ? [{ label: '$(inbox) Inbox', description: 'out of every folder', id: m.INBOX }] : [];
  for (const f of folderDefs()) {
    if (exclude && f.id === exclude) continue;
    items.push({ label: `$(${f.icon || 'folder'}) ${f.name}`, description: f.description || '', id: f.id });
  }
  const pick = await vscode.window.showQuickPick(items, { placeHolder: `Move ${title} to...` });
  return pick && pick.id;
}

// The open needs a need can link to, with the current links ticked. Returns the chosen refs (key, else id).
async function pickLinks(it, current, placeHolder) {
  const view = TREE_STATE.view;
  const items = [];
  const seen = new Set();
  for (const p of (view ? view.projects : [])) for (const e of p.sessions) for (const other of e.items) {
    if (other.id === it.id) continue;
    const ref = other.key || other.id;
    seen.add(other.id);
    if (other.key) seen.add(other.key);
    items.push({ label: other.title, description: `${p.name} / ${e.session.label || 'no session'}`, ref, picked: current.includes(ref) || current.includes(other.id) });
  }
  for (const ref of current) if (!seen.has(ref)) items.push({ label: ref, description: 'not open now', ref, picked: true });
  if (!items.length) { vscode.window.showInformationMessage('Waiting On You: no other open need to link.'); return undefined; }
  const picks = await vscode.window.showQuickPick(items, { placeHolder, canPickMany: true });
  return picks && picks.map((x) => x.ref);
}

// The answer typed into a need's session by "Tell the agent now": what the user did with the need.
function tellPrompt(it) {
  const byId = new Map(folderDefs().map((f) => [f.id, f]));
  const place = m.itemPlace(it, byId);
  const c = it.choice || {};
  let what;
  if (place === 'done') what = c.how === 'picked' ? `I chose "${c.option}".` : (c.option ? `Done: the default "${c.option}" applies.` : 'Done.');
  else if (place === 'delayed') {
    const until = m.folderUntil(it, byId);
    what = `Not now${until ? `, until ${until}` : ''}.${c.option ? ` For now the default "${c.option}" applies.` : ''}`;
  } else if (place === 'dismissed') what = 'No longer needed: do nothing more about it.';
  else if (place === 'archived') what = 'Archived: do nothing more about it.';
  else what = 'It is back in my list: wait for my answer.';
  return `Re "${it.title}" (${it.key || it.id}): ${what}`;
}

// One of a need's options, its default marked. Undefined: cancelled.
async function pickOption(it, placeHolder) {
  const def = m.itemDefault(it);
  const items = m.itemOptions(it).map((o) => ({ label: o, description: o === def ? '(default)' : '', option: o }));
  if (!items.length) { vscode.window.showInformationMessage('Waiting On You: this need has no options.'); return undefined; }
  const pick = await vscode.window.showQuickPick(items, { placeHolder: placeHolder || `"${it.title}": which option? (it is then done, and its agent is told)` });
  return pick && pick.option;
}

// One form to put a need or a whole session in a folder. Rows: Save; the folder; for a need with options going
// to Done, the option; the folder's own fields (* = required); then the basic values: note, priority, due date
// and, for a need, its links. Pick a row to change it; Escape on the form cancels.
// Returns { folder, values, changes, option } (changes: only the basic values that were changed).
async function folderForm({ subject, folderId, current, basic, it = null, session = false }) {
  let folder = m.findFolder(folderDefs(), folderId);
  if (!folder) return undefined;
  const typed = {}; // per folder id, so going back to a folder keeps what was typed for it
  const valuesOf = (f) => { if (!typed[f.id]) typed[f.id] = { ...(current(f.id) || {}) }; return typed[f.id]; };
  const b = { ...basic };
  const changed = new Set();
  const keep = session ? '(each need keeps its own)' : '(empty)';
  const def = it ? m.itemDefault(it) : '';
  // a need already in Done keeps its pick unless another is chosen: the Option row starts there
  const picked = it && m.folderOf(it) === 'done' && it.choice && it.choice.how === 'picked' && m.itemOptions(it).includes(it.choice.option);
  let option = picked ? it.choice.option : undefined;
  let problem = '';
  for (;;) {
    const mine = valuesOf(folder);
    const fields = folder.fields || [];
    const choosing = Boolean(it && folder.resolves === 'done' && m.itemOptions(it).length);
    const forNow = def && folder.until ? ` · for now: ${def} (the default)` : '';
    const rows = [
      { label: '$(check) Save', description: problem || `to ${folder.name}${forNow}`, id: 'save' },
      { label: '$(folder) Folder', description: folder.name, detail: folder.description || undefined, id: 'folder' },
    ];
    if (choosing) rows.push({ label: '$(list-selection) Option', description: option || (def ? `${def} (the default)` : '(none)'), id: 'option' });
    const sep = (label) => { if (SEPARATOR !== undefined) rows.push({ label, kind: SEPARATOR }); };
    if (fields.length) sep(`${folder.name} fields`);
    for (const f of fields) {
      rows.push({ label: `$(symbol-field) ${f.label || f.key}${f.required ? ' *' : ''}`, description: shownValue(mine[f.key]), id: `field:${f.key}`, field: f });
    }
    sep(session ? 'Basic (for the session and each of its needs)' : 'Basic');
    if (!fields.some((f) => f.key === 'note')) rows.push({ label: '$(note) Note', description: shownValue(b.note), id: 'note' });
    rows.push({ label: '$(arrow-up) Priority', description: shownValue(b.priority, keep), id: 'priority' });
    rows.push({ label: '$(calendar) Due date', description: shownValue(b.due, keep), id: 'due' });
    if (it) {
      rows.push({ label: '$(arrow-right) Depends on', description: shownValue(b.depends_on), id: 'depends_on' });
      rows.push({ label: '$(link) Related to', description: shownValue(b.related_to), id: 'related_to' });
    }
    const pick = await vscode.window.showQuickPick(rows, { title: subject, placeHolder: 'Pick a row to change it, then Save (Escape cancels)', ignoreFocusOut: true });
    if (!pick) return undefined;
    problem = '';
    if (pick.id === 'save') {
      try { m.applyFields(folder, {}, mine); } catch (err) { problem = `$(error) ${err.message}`; continue; }
      if (choosing && !option && !def) { problem = '$(error) This need has no default: pick its option'; continue; }
      const changes = {};
      for (const k of changed) changes[k] = b[k];
      return { folder, values: mine, changes, option: choosing ? option : undefined };
    }
    if (pick.id === 'folder') {
      const id = await pickFolder(subject, { inbox: false });
      if (id) folder = m.findFolder(folderDefs(), id) || folder;
    } else if (pick.id === 'option') {
      const v = await pickOption(it, `"${it.title}": which option?`);
      if (v) option = v;
    } else if (pick.field) {
      const v = await askField(folder, pick.field, mine[pick.field.key]);
      if (v !== undefined) mine[pick.field.key] = v;
    } else if (pick.id === 'note') {
      const v = await vscode.window.showInputBox({ prompt: `Note on ${subject}`, value: b.note || '' });
      if (v !== undefined) { b.note = v; changed.add('note'); }
    } else if (pick.id === 'priority') {
      const v = await vscode.window.showQuickPick(m.PRIORITIES, { placeHolder: `Priority (now ${b.priority || 'normal'})` });
      if (v) { b.priority = v; changed.add('priority'); }
    } else if (pick.id === 'due') {
      const v = await vscode.window.showInputBox({ prompt: 'Due date (none to clear)', value: b.due || '', placeHolder: 'YYYY-MM-DD, tomorrow, 3d, 2w, none', validateInput: dueCheck });
      if (v !== undefined) { b.due = v.trim().toLowerCase() === 'none' ? '' : v.trim(); changed.add('due'); }
    } else if (pick.id === 'depends_on' || pick.id === 'related_to') {
      const v = await pickLinks(it, b[pick.id] || [], pick.id === 'depends_on' ? `"${it.title}" waits for...` : `"${it.title}" is related to...`);
      if (v) { b[pick.id] = v; changed.add(pick.id); }
    }
  }
}

async function pickOtherNeed(it, placeHolder) {
  const view = TREE_STATE.view;
  const items = [];
  for (const p of (view ? view.projects : [])) for (const e of p.sessions) for (const other of e.items) {
    if (other.id !== it.id) items.push({ label: other.title, description: `${p.name} / ${e.session.label || 'no session'}`, id: other.key || other.id });
  }
  if (!items.length) { vscode.window.showInformationMessage('Waiting On You: no other open need to link.'); return undefined; }
  const pick = await vscode.window.showQuickPick(items, { placeHolder });
  return pick && pick.id;
}

// ------------------------------------------------------------------ tree: project docs

class DocsProvider {
  constructor() {
    this.emitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.emitter.event;
  }
  fire() { this.emitter.fire(undefined); }
  getTreeItem(node) { return node.treeItem; }
  getChildren(node) {
    if (!node) {
      const cfg = m.readJson(path.join(storeHome(), 'config.json')) || {};
      const confs = m.projectConfs(cfg).filter((p) => p.docs && typeof p.docs === 'object' && Object.keys(p.docs).length);
      if (!confs.length) return [];
      return confs.map((conf) => {
        const ti = new vscode.TreeItem(conf.name, vscode.TreeItemCollapsibleState.Expanded);
        ti.id = `docs:${conf.name}`;
        ti.iconPath = new vscode.ThemeIcon('root-folder');
        ti.tooltip = m.cleanPath(conf.root);
        return { kind: 'dproject', conf, treeItem: ti };
      });
    }
    if (node.kind === 'dproject') {
      return Object.entries(node.conf.docs).map(([label, glob]) => {
        const ti = new vscode.TreeItem(label, vscode.TreeItemCollapsibleState.Collapsed);
        ti.id = `docs:${node.conf.name}:${label}`;
        ti.description = glob;
        ti.iconPath = new vscode.ThemeIcon('folder-library');
        return { kind: 'dgroup', conf: node.conf, glob, treeItem: ti };
      });
    }
    if (node.kind === 'dgroup') {
      return m.listDocs(node.conf.root, node.glob).map((f) => {
        const uri = vscode.Uri.file(path.join(node.conf.root, f.rel));
        const ti = new vscode.TreeItem(uri, vscode.TreeItemCollapsibleState.None);
        ti.label = path.basename(f.rel);
        const dir = path.dirname(f.rel);
        ti.description = `${m.age(new Date(f.mtime).toISOString())}${dir && dir !== '.' ? ` · ${dir}` : ''}`;
        ti.command = { command: 'vscode.open', title: 'Open', arguments: [uri] };
        return { kind: 'doc', treeItem: ti };
      });
    }
    return [];
  }
}

// ------------------------------------------------------------------ read-only previews (session, need)

function findConf(name) {
  const cfg = m.readJson(path.join(storeHome(), 'config.json')) || {};
  return m.projectConfs(cfg).find((p) => p.name === name);
}

function sessionMarkdown(id) {
  const home = storeHome();
  const s = m.readJson(path.join(home, 'sessions', `${m.safeName(id)}.json`));
  if (!s) return `# Session ${id}\n\nNo session file.`;
  const state = m.effectiveState(s);
  const items = m.readDir(path.join(home, 'items', 'open')).filter((it) => it.session === s.id);
  const resume = RESUME[toolOf(s)];
  const lines = [
    `# ${sessionTitle(s)}`,
    '',
    `**${STATE_TEXT[state] || state}** since ${m.age(s.since)} (${s.since || '?'}) · ${TOOL_TEXT[toolOf(s)] || toolOf(s)} · project **${s.project || '?'}** · folder \`${m.cleanPath(s.cwd || '')}\``,
    '',
    `Session \`${s.id}\` · started ${s.started || '?'}${resume ? ` · in a terminal: \`${resume(s.id)}\`` : ''}`,
  ];
  if (state === 'permission' && s.permission) lines.push('', `**Waiting on a permission prompt:** ${s.permission}`);
  const untold = m.pendingSignals(home, s.id);
  if (untold.length) {
    lines.push('', `## To tell the agent (${untold.length})`, '', 'Its agent is told on its next prompt (or when it runs `waiting-on-you decisions`).', '');
    for (const x of untold) lines.push(`- ${x.title || x.item}: ${x.event}${m.choiceWords(x.choice) ? ` (${m.choiceWords(x.choice)})` : ''}`);
  }
  if (items.length) {
    lines.push('', `## Waiting on you (${items.length})`, '');
    for (const it of items) lines.push(`- **${it.kind}** ${it.title}${it.refs && it.refs.length ? ` (${it.refs.join(', ')})` : ''}`);
  }
  if (s.last_message) lines.push('', '## Last message', '', s.last_message);
  if (s.last_prompt) lines.push('', '## Last prompt', '', '```text', s.last_prompt, '```');
  return lines.join('\n');
}

function itemMarkdown(id) {
  const home = storeHome();
  const it = m.readJson(path.join(home, 'items', 'open', `${m.safeName(id)}.json`))
    || m.readJson(path.join(home, 'items', 'resolved', `${m.safeName(id)}.json`));
  if (!it) return `# Need ${id}\n\nNo item file.`;
  const s = it.session ? m.readJson(path.join(home, 'sessions', `${m.safeName(it.session)}.json`)) : null;
  const conf = findConf(it.project);
  const refs = (it.refs || []).map((r) => { const u = m.resolveLink(r, conf); return u ? `[${r}](${u})` : `\`${r}\``; });
  const lines = [
    `# ${it.title}`,
    '',
    `**${it.kind}**: ${KIND_HELP[it.kind] || ''} · status **${it.status || 'open'}** · project **${it.project || '?'}** · session ${s ? `**${sessionTitle(s)}**` : '(none)'}`,
    '',
    `Added ${it.created || '?'} by ${it.by || 'agent'} · updated ${it.updated || '?'} · id \`${it.id}\`${it.key ? ` · key \`${it.key}\`` : ''}`,
  ];
  if (refs.length) lines.push('', `Links: ${refs.join(', ')}`);
  const folder = folderDefs().find((f) => f.id === m.folderOf(it));
  if (folder) {
    const values = folderValues(it, folder.id);
    const shown = (folder.fields || []).filter((f) => values[f.key] !== undefined && values[f.key] !== '').map((f) => `${f.label || f.key}: ${values[f.key]}`);
    lines.push('', `Folder: **${folder.name}**${shown.length ? ` · ${shown.join(' · ')}` : ''}`);
  }
  const facts = [];
  if (it.priority && it.priority !== 'normal') facts.push(`priority **${it.priority}**`);
  if (it.due) facts.push(`due **${it.due}**`);
  if (it.depends_on && it.depends_on.length) facts.push(`depends on ${it.depends_on.map((x) => `\`${x}\``).join(', ')}`);
  if (it.related_to && it.related_to.length) facts.push(`related to ${it.related_to.map((x) => `\`${x}\``).join(', ')}`);
  if (facts.length) lines.push('', facts.join(' · '));
  if (m.itemOptions(it).length) lines.push('', `**Options:** ${optionsMarkdown(it)}`);
  const words = m.choiceWords(it.choice);
  if (words) lines.push('', `**Choice:** ${words}${it.choice.until ? `, until ${it.choice.until}` : ''}`);
  const signal = it.session ? m.readSignal(home, it.session, it.id) : null;
  if (signal && signal.pending) lines.push('', `Its agent is told on its next prompt: ${signal.event}.`);
  else if (signal && signal.told) lines.push('', `Its agent was told: ${signal.event} (${signal.told}).`);
  if (it.note) lines.push('', `**Note:** ${it.note}`);
  if (it.detail) lines.push('', '## Detail', '', it.detail);
  if (it.history && it.history.length) {
    lines.push('', '## History', '');
    for (const h of it.history) lines.push(`- ${h.at}: ${h.what}`);
  }
  return lines.join('\n');
}

class PreviewProvider {
  constructor() {
    this.emitter = new vscode.EventEmitter();
    this.onDidChange = this.emitter.event;
    this.open = new Set();
  }
  provideTextDocumentContent(uri) {
    this.open.add(uri.toString());
    const [, type, file] = uri.path.split('/');
    const id = decodeURIComponent((file || '').replace(/\.md$/, ''));
    return type === 'session' ? sessionMarkdown(id) : itemMarkdown(id);
  }
  fire() { for (const u of this.open) this.emitter.fire(vscode.Uri.parse(u)); }
}

async function showPreview(type, id) {
  const uri = vscode.Uri.parse(`${SCHEME}:/${type}/${encodeURIComponent(id)}.md`);
  try {
    await vscode.commands.executeCommand('markdown.showPreview', uri);
  } catch {
    const doc = await vscode.workspace.openTextDocument(uri);
    await vscode.window.showTextDocument(doc, { preview: true });
  }
}

// ------------------------------------------------------------------ actions

async function copyResume(s) {
  const resume = RESUME[toolOf(s)];
  const text = resume ? resume(s.id) : s.id;
  await vscode.env.clipboard.writeText(text);
  vscode.window.showInformationMessage(`Waiting On You: copied "${text}". Run it in a terminal in ${m.cleanPath(s.cwd || '')}.`);
}

async function openSession(s, prompt) {
  if (!s || !s.id) return;
  if (toolOf(s) !== 'claude-code') { await copyResume(s); return; }
  const run = async () => {
    try {
      // Claude Code's own command (internal; an update can change it): opens the session, with text typed in.
      await vscode.commands.executeCommand('claude-vscode.editor.open', s.id, prompt);
    } catch (err) {
      await copyResume(s);
    }
  };
  const folders = (vscode.workspace.workspaceFolders || []).map((f) => m.pathKey(f.uri.fsPath));
  if (folders.includes(m.pathKey(s.cwd))) return run();
  const pick = await vscode.window.showInformationMessage(
    `This session runs in ${m.cleanPath(s.cwd)}, not in this window's folder.`,
    'Open its folder', 'Try here', 'Copy resume command');
  if (pick === 'Open its folder') {
    await vscode.commands.executeCommand('vscode.openFolder', vscode.Uri.file(s.cwd), { forceNewWindow: true });
  } else if (pick === 'Try here') {
    await run();
  } else if (pick === 'Copy resume command') {
    await copyResume(s);
  }
  return undefined;
}

// A new Claude Code chat in a project's folder, with text typed in. When the folder is not this window's,
// the text is copied and the folder can be opened in a new window. intro: why, e.g. '"X" has no session.'
async function newChat(root, prompt, intro) {
  if (prompt) await vscode.env.clipboard.writeText(prompt);
  const here = !root || (vscode.workspace.workspaceFolders || []).some((f) => m.pathKey(f.uri.fsPath) === m.pathKey(root));
  if (here) {
    try {
      await vscode.commands.executeCommand('claude-vscode.editor.open', undefined, prompt || undefined);
      return;
    } catch { /* fall through to the notice */ }
    vscode.window.showInformationMessage(`Waiting On You: ${prompt ? 'the text is copied. ' : ''}Start a Claude Code chat${prompt ? ' and paste it' : ''}.`);
    return;
  }
  const pick = await vscode.window.showInformationMessage(
    `${intro} ${prompt ? 'The text for the agent is copied. ' : ''}Open ${m.cleanPath(root)} and ${prompt ? 'paste it into' : 'start'} a new chat.`,
    'Open its folder');
  if (pick === 'Open its folder') await vscode.commands.executeCommand('vscode.openFolder', vscode.Uri.file(root), { forceNewWindow: true });
}

// The folder of a project: from the view, else from config.json.
function projectRootOf(p, project) {
  return (p && p.root) || ((p && p.conf) || findConf(project) || {}).root || '';
}

// The sessions of a project that are not closed, newest first.
function projectSessions(project) {
  return m.readDir(path.join(storeHome(), 'sessions'))
    .filter((s) => s.id && s.project === project && m.effectiveState(s) !== 'closed')
    .sort((a, b) => m.parseIso(b.updated) - m.parseIso(a.updated))
    .slice(0, 15);
}

function execFileP(cmd, args, timeout) {
  return new Promise((resolve, reject) => {
    execFile(cmd, args, { timeout, windowsHide: true }, (err, stdout, stderr) => {
      if (err) { err.stdout = stdout; err.stderr = stderr; reject(err); } else resolve({ stdout, stderr });
    });
  });
}

async function findPython() {
  const custom = setting('python', '');
  const candidates = custom ? [[custom, []]]
    : WIN ? [['py', ['-3']], ['python', []], ['python3', []]] : [['python3', []], ['python', []]];
  for (const [cmd, pre] of candidates) {
    try {
      const { stdout } = await execFileP(cmd, [...pre, '-c', 'import sys;print(sys.version_info>=(3,9));print(sys.executable)'], 15000);
      const [ok, exe] = stdout.trim().split(/\r?\n/);
      if (ok === 'True' && exe) return exe.trim();
    } catch { /* try the next one */ }
  }
  return null;
}

// ------------------------------------------------------------------ activation

function activate(context) {
  // The extension acts for the user, never as an agent. A VS Code started from an agent's shell can inherit that
  // session's id; with it, the user's Done would count as the agent's own change and the agent would not be told.
  delete process.env.WAITING_ON_YOU_SESSION;
  const state = TREE_STATE;
  const needs = new NeedsProvider(state);
  const docs = new DocsProvider();
  const previews = new PreviewProvider();
  const output = vscode.window.createOutputChannel('Waiting On You');
  const needsView = vscode.window.createTreeView('waitingOnYou.needs', { treeDataProvider: needs, showCollapseAll: true });
  const folders = new FoldersProvider(state);
  const foldersView = vscode.window.createTreeView('waitingOnYou.folders', { treeDataProvider: folders, showCollapseAll: true });
  const docsView = vscode.window.createTreeView('waitingOnYou.docs', { treeDataProvider: docs, showCollapseAll: true });
  const status = vscode.window.createStatusBarItem('waitingOnYou.status', vscode.StatusBarAlignment.Left, 100);
  status.name = 'Waiting On You';
  status.command = 'waitingOnYou.focus';
  context.subscriptions.push(needsView, foldersView, docsView, status, output,
    vscode.workspace.registerTextDocumentContentProvider(SCHEME, previews),
    vscode.window.registerFileDecorationProvider(new NodeDecorations()));

  const bundledCore = path.join(context.extensionPath, 'python', 'waiting_on_you.py');
  const placeCore = () => {
    try { return m.installCore(storeHome(), bundledCore); } catch (err) { output.appendLine(`could not place the hook script: ${err}`); return null; }
  };
  placeCore();

  const notifyNew = (view) => {
    const keys = new Map();
    for (const p of view.projects) {
      for (const e of p.sessions) {
        if (e.state === 'permission') {
          keys.set(`perm:${e.session.id}:${e.session.since}`,
            `${p.name} / ${sessionTitle(e.session)} needs permission${e.session.permission ? `: ${e.session.permission}` : ''}`);
        }
        for (const it of e.items) keys.set(`item:${it.id}`, `${p.name} / ${e.session.label || 'no session'}: ${it.kind}: ${it.title}`);
      }
    }
    const fresh = state.known ? [...keys.keys()].filter((k) => !state.known.has(k)) : [];
    state.known = new Set(keys.keys());
    if (!fresh.length || !setting('notify', true) || !vscode.window.state.focused) return;
    const text = fresh.length === 1 ? keys.get(fresh[0]) : `${fresh.length} new: ${keys.get(fresh[0])}, ...`;
    vscode.window.showInformationMessage(`Waiting On You: ${text}`, 'Show').then((pick) => {
      if (pick === 'Show') vscode.commands.executeCommand('waitingOnYou.focus');
    });
  };

  const refresh = () => {
    const view = m.buildView(storeHome(), { idleHours: Number(setting('idleHours', 12)) });
    state.view = view;
    needs.fire();
    folders.fire();
    previews.fire();
    const n = view.count;
    needsView.badge = n ? { value: n, tooltip: `${n} waiting on you` } : undefined;
    if (n && setting('statusBar', true)) {
      status.text = `$(bell-dot) ${n} waiting`;
      const lines = [];
      for (const p of view.projects) {
        for (const e of p.sessions) {
          if (e.state === 'permission') lines.push(`${p.name} / ${e.session.label}: needs permission`);
          for (const it of e.items) lines.push(`${p.name} / ${e.session.label || 'no session'}: ${it.title}`);
        }
      }
      status.tooltip = `Waiting on you:\n${lines.slice(0, 12).join('\n')}${lines.length > 12 ? '\n...' : ''}`;
      status.show();
    } else {
      status.hide();
    }
    notifyNew(view);
  };

  let timer = null;
  const schedule = () => {
    clearTimeout(timer);
    timer = setTimeout(() => { try { refresh(); } catch (err) { output.appendLine(`refresh: ${err}`); } }, 300);
  };

  let watcher = null;
  const startWatch = () => {
    if (watcher) { try { watcher.close(); } catch { /* closed */ } watcher = null; }
    const home = storeHome();
    try {
      fs.mkdirSync(home, { recursive: true });
      // recursive fs.watch: Windows and macOS always, Linux from Node 20; the 30 s poll covers the rest
      watcher = fs.watch(home, { recursive: true }, (_event, name) => {
        if (!name || !String(name).includes('.tmp-')) schedule();
      });
      watcher.on('error', () => { /* the 30 s poll keeps working */ });
    } catch (err) {
      output.appendLine(`watch: ${err}`);
    }
  };
  startWatch();
  const poll = setInterval(schedule, 30000);
  const docsPoll = setInterval(() => docs.fire(), 120000);
  context.subscriptions.push({
    dispose: () => {
      clearInterval(poll);
      clearInterval(docsPoll);
      clearTimeout(timer);
      if (watcher) watcher.close();
    },
  });
  context.subscriptions.push(vscode.workspace.onDidChangeConfiguration((ev) => {
    if (ev.affectsConfiguration('waitingOnYou')) { placeCore(); startWatch(); refresh(); docs.fire(); }
  }));

  // The notice after a need moved: what was recorded and whether its agent is told; Undo, and "Tell the agent
  // now" (opens its session with the answer typed in) while the agent has not been told.
  const noticeAfter = async (it, label, undo) => {
    const words = m.choiceWords(it.choice);
    const signal = it.session ? m.readSignal(storeHome(), it.session, it.id) : null;
    const tell = Boolean(signal && signal.pending);
    const buttons = tell ? ['Undo', 'Tell the agent now'] : ['Undo'];
    const pick = await vscode.window.showInformationMessage(
      `Waiting On You: ${label}: ${it.title}${words ? ` (${words})` : ''}${tell ? '. Its agent is told on its next prompt.' : ''}`, ...buttons);
    if (pick === 'Undo') {
      try { undo(); } catch (err) { vscode.window.showErrorMessage(`Waiting On You: ${err.message}`); }
      refresh();
    } else if (pick === 'Tell the agent now') {
      const s = m.readJson(path.join(storeHome(), 'sessions', `${m.safeName(it.session)}.json`));
      if (s) await openSession(s, tellPrompt(it));
    }
  };

  // Done on a need with options records its default; with no default, it asks for the option first.
  const resolveNode = async (node, outcome, askNote, option) => {
    if (!node || !node.it) return;
    const it = node.it;
    if (outcome === 'done' && option === undefined && m.itemOptions(it).length && !m.itemDefault(it)) {
      option = await pickOption(it, `"${it.title}" has no default: which option? (it is then done)`);
      if (!option) return;
    }
    let note = '';
    if (askNote) {
      note = await vscode.window.showInputBox({ prompt: `${outcome}: ${it.title}`, placeHolder: 'Note, e.g. "yes, go on"' });
      if (note === undefined) return;
    }
    const previous = m.folderOf(it) || m.INBOX;
    let done;
    try { done = m.resolveItem(storeHome(), it.id, outcome, note, 'you', option); } catch (err) { vscode.window.showErrorMessage(`Waiting On You: ${err.message}`); return; }
    refresh();
    if (!done) { vscode.window.showWarningMessage('Waiting On You: this need is already resolved.'); return; }
    await noticeAfter(done, outcome, () => m.moveToFolder(storeHome(), done.id, previous, {}));
  };

  const connect = async (tool) => {
    const script = placeCore();
    if (!script) { vscode.window.showErrorMessage('Waiting On You: could not place the hook script. See the "Waiting On You" output.'); output.show(); return; }
    const python = await findPython();
    if (!python) {
      const pick = await vscode.window.showErrorMessage(
        'Waiting On You needs Python 3.9 or later for the agent hooks. Install it, or set "waitingOnYou.python".',
        'Get Python', 'Open setting');
      if (pick === 'Get Python') vscode.env.openExternal(vscode.Uri.parse('https://www.python.org/downloads/'));
      if (pick === 'Open setting') vscode.commands.executeCommand('workbench.action.openSettings', 'waitingOnYou.python');
      return;
    }
    output.appendLine(`> ${python} -I ${script} setup ${tool}`);
    try {
      const { stdout, stderr } = await execFileP(python, ['-I', script, 'setup', tool], 30000);
      output.appendLine(stdout.trim());
      if (stderr.trim()) output.appendLine(stderr.trim());
      const first = stdout.trim().split(/\r?\n/)[0] || 'done';
      vscode.window.showInformationMessage(`Waiting On You: ${first}${tool === 'codex' ? ' Codex asks you to trust the new hooks once.' : ''}`, 'Show output')
        .then((pick) => { if (pick === 'Show output') output.show(); });
    } catch (err) {
      output.appendLine(String(err.stderr || err.message || err));
      output.show();
      vscode.window.showErrorMessage(`Waiting On You: setup ${tool} failed. See the "Waiting On You" output.`);
    }
    refresh();
  };

  // restore: the values the form changed, as they were before (Undo puts them back too). picked: the option the
  // user had chosen when the need was in Done before. Undo puts the choice back as it was: that option, else the
  // default (keep: false, so a pick made by the move itself does not stay).
  const afterMove = async (moved, previous, label, restore, picked) => {
    refresh();
    if (!moved) { vscode.window.showWarningMessage('Waiting On You: this need is gone from the store.'); return; }
    await noticeAfter(moved, label, () => {
      m.moveToFolder(storeHome(), moved.id, previous || m.INBOX, {}, 'you', undefined, { option: previous === 'done' ? picked : undefined, keep: false });
      if (restore && Object.keys(restore).length) m.editItem(storeHome(), moved.id, restore);
    });
  };
  // A need into a folder through the form (Inbox needs no form); Delay and Archive open it preset to their folder.
  const moveNode = async (node, folderId) => {
    if (!node || !node.it) return;
    const it = node.it;
    const previous = m.folderOf(it) || m.INBOX;
    const picked = previous === 'done' && it.choice && it.choice.how === 'picked' ? it.choice.option : undefined;
    const target = folderId || await pickFolder(`"${it.title}"`, { exclude: m.folderOf(it) });
    if (!target) return;
    try {
      if (target === m.INBOX) { await afterMove(m.moveToFolder(storeHome(), it.id, m.INBOX, {}), previous, 'moved to Inbox', {}, picked); return; }
      const result = await folderForm({
        subject: `"${it.title}"`, folderId: target, current: (fid) => folderValues(it, fid), it,
        basic: { note: it.note || '', priority: it.priority || 'normal', due: it.due || '', depends_on: it.depends_on || [], related_to: it.related_to || [] },
      });
      if (!result) return;
      const before = { note: it.note || '', priority: it.priority || 'normal', due: it.due || '', depends_on: it.depends_on || [], related_to: it.related_to || [] };
      const restore = {};
      for (const k of Object.keys(result.changes)) restore[k] = before[k];
      const { note, ...rest } = result.changes; // the note goes with the move, so the agent's signal carries it
      const moved = m.moveToFolder(storeHome(), it.id, result.folder.id, result.values, 'you', undefined, { option: result.option, note });
      if (moved && Object.keys(rest).length) m.editItem(storeHome(), it.id, rest);
      await afterMove(moved, previous, `moved to ${result.folder.name}`, restore, picked);
    } catch (err) {
      vscode.window.showErrorMessage(`Waiting On You: ${err.message}`);
    }
  };
  // A whole session into a folder: the session and every open need of it (Inbox takes it out again).
  const sessionToFolder = async (node, folderId) => {
    const s = node && node.e && node.e.session;
    if (!s || !s.id) return;
    const home = storeHome();
    const record = m.loadSessionFolders(home).get(s.id) || {};
    const target = folderId || await pickFolder(`session "${sessionTitle(s)}"`, { exclude: record.folder || '' });
    if (!target) return;
    try {
      if (target === m.INBOX) {
        const { moved } = m.moveSessionToFolder(home, s.id, m.INBOX, {});
        refresh();
        vscode.window.showInformationMessage(`Waiting On You: session "${sessionTitle(s)}" is out of its folder (${moved.length} open need${moved.length === 1 ? '' : 's'} in the inbox).`);
        return;
      }
      const open = m.readDir(path.join(home, 'items', 'open')).filter((it) => it.session === s.id).length;
      const result = await folderForm({
        subject: `session "${sessionTitle(s)}" (${open} open need${open === 1 ? '' : 's'})`, folderId: target, session: true,
        current: (fid) => (record.fields || {})[fid], basic: { note: record.note || '', priority: '', due: '' },
      });
      if (!result) return;
      // Done: a need with options and no default needs its option, as Done on the need alone asks for it
      const picks = {};
      if (result.folder.resolves === 'done') {
        for (const it of m.readDir(path.join(home, 'items', 'open')).filter((x) => x.session === s.id)) {
          if (!m.itemOptions(it).length || m.itemDefault(it)) continue;
          const option = await pickOption(it, `"${it.title}" has no default: which option? (Escape cancels the move)`);
          if (!option) return;
          picks[it.id] = option;
        }
      }
      const { moved } = m.moveSessionToFolder(home, s.id, result.folder.id, result.values, { ...result.changes, picks });
      refresh();
      vscode.window.showInformationMessage(`Waiting On You: session "${sessionTitle(s)}" moved to ${result.folder.name} (${moved.length} need${moved.length === 1 ? '' : 's'} with it).`, 'Show folders')
        .then((pick) => { if (pick) vscode.commands.executeCommand('waitingOnYou.folders.focus'); });
    } catch (err) {
      vscode.window.showErrorMessage(`Waiting On You: ${err.message}`);
    }
  };
  const linkNode = async (node, kind) => {
    if (!node || !node.it) return;
    const other = await pickOtherNeed(node.it, kind === 'depends' ? `"${node.it.title}" waits for...` : `"${node.it.title}" is related to...`);
    if (!other) return;
    m.linkItem(storeHome(), node.it.id, kind === 'depends' ? [other] : [], kind === 'depends' ? [] : [other]);
    refresh();
  };
  const unlinkNode = async (node) => {
    if (!node || !node.it) return;
    const items = [...(node.it.depends_on || []).map((x) => ({ label: x, description: 'depends on', kind: 'depends' })),
      ...(node.it.related_to || []).map((x) => ({ label: x, description: 'related to', kind: 'related' }))];
    if (!items.length) { vscode.window.showInformationMessage('Waiting On You: this need has no links.'); return; }
    const pick = await vscode.window.showQuickPick(items, { placeHolder: 'Remove which link?' });
    if (!pick) return;
    m.linkItem(storeHome(), node.it.id, pick.kind === 'depends' ? [pick.label] : [], pick.kind === 'depends' ? [] : [pick.label], true);
    refresh();
  };
  const newFolder = async () => {
    const name = await vscode.window.showInputBox({ prompt: 'New folder: name', placeHolder: 'Waiting for vendor' });
    if (!name || !name.trim()) return;
    const colors = ['red', 'orange', 'yellow', 'green', 'blue', 'purple', 'gray', 'none'];
    const color = await vscode.window.showQuickPick(colors, { placeHolder: 'Colour' });
    if (!color) return;
    const icon = await vscode.window.showInputBox({ prompt: 'Icon (a codicon name)', value: 'folder' });
    if (icon === undefined) return;
    const counts = await vscode.window.showQuickPick(['Yes: its needs wait on me', 'No: keep them out of the count'], { placeHolder: 'Do its needs count as waiting on you?' });
    if (!counts) return;
    const spec = await vscode.window.showInputBox({
      prompt: 'Fields (optional), comma separated: KEY[:TYPE[:LABEL]][!]', placeHolder: 'eta:date:ETA!, size:choice=s|m|l, contact:text',
      validateInput: (text) => { try { text.split(',').filter((x) => x.trim()).forEach(m.parseFieldSpec); return undefined; } catch (err) { return err.message; } },
    });
    if (spec === undefined) return;
    try {
      const fields = spec.split(',').filter((x) => x.trim()).map(m.parseFieldSpec);
      const made = m.addFolder(storeHome(), { name: name.trim(), color: color === 'none' ? '' : color, icon: icon || 'folder', counts: counts.startsWith('Yes'), fields });
      vscode.window.showInformationMessage(`Waiting On You: folder "${made.name}" added.`);
    } catch (err) {
      vscode.window.showErrorMessage(`Waiting On You: ${err.message}`);
    }
    refresh();
  };

  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('waitingOnYou.moveToFolder', (node) => moveNode(node));
  reg('waitingOnYou.delay', (node) => moveNode(node, 'delayed'));
  reg('waitingOnYou.archive', (node) => moveNode(node, 'archived'));
  reg('waitingOnYou.restore', (node) => moveNode(node, m.INBOX));
  reg('waitingOnYou.sessionToFolder', (node) => sessionToFolder(node));
  reg('waitingOnYou.restoreSession', (node) => sessionToFolder(node, m.INBOX));
  reg('waitingOnYou.addDependency', (node) => linkNode(node, 'depends'));
  reg('waitingOnYou.addRelated', (node) => linkNode(node, 'related'));
  reg('waitingOnYou.removeLink', (node) => unlinkNode(node));
  reg('waitingOnYou.setDue', async (node) => {
    if (!node || !node.it) return;
    const due = await vscode.window.showInputBox({
      prompt: `Due date for "${node.it.title}" (none to clear)`, value: node.it.due || '', placeHolder: 'YYYY-MM-DD, tomorrow, 3d, 2w, none',
      validateInput: (text) => { if (!text.trim() || text.trim().toLowerCase() === 'none') return undefined; try { m.parseDate(text); return undefined; } catch (err) { return err.message; } },
    });
    if (due === undefined) return;
    m.editItem(storeHome(), node.it.id, { due });
    refresh();
  });
  reg('waitingOnYou.setPriority', async (node) => {
    if (!node || !node.it) return;
    const priority = await vscode.window.showQuickPick(m.PRIORITIES, { placeHolder: `Priority of "${node.it.title}" (now ${node.it.priority || 'normal'})` });
    if (!priority) return;
    m.editItem(storeHome(), node.it.id, { priority });
    refresh();
  });
  reg('waitingOnYou.newFolder', () => newFolder());
  reg('waitingOnYou.showFolders', () => vscode.commands.executeCommand('waitingOnYou.folders.focus'));

  // The "Add project docs" reminder
  const docsPrompt = (p, root) => `Please set up the Waiting On You project docs for "${p.name}" (folder ${root}). `
    + 'Find where this project keeps its plans, reports, findings or other notes, then run once: '
    + `waiting-on-you project add "${p.name}" "${root}" --doc "Plans=docs/plans/*.md" --doc "Notes=notes/**/*.md" `
    + '(one --doc LABEL=GLOB per group, globs relative to the folder; if the command is not on PATH, '
    + 'use: python ~/.waiting-on-you/bin/waiting_on_you.py ...).';
  const askAgent = async (node) => {
    const p = node.p;
    const root = node.r.root || p.root;
    const prompt = docsPrompt(p, m.cleanPath(root));
    const sessions = p.sessions.filter((e) => e.session.id).map((e) => e.session);
    if (sessions.length) {
      const pick = sessions.length === 1 ? sessions[0] : (await vscode.window.showQuickPick(
        sessions.map((s) => ({ label: sessionTitle(s), description: `${s.state || ''} ${m.age(s.updated)}`, s })),
        { placeHolder: `Ask which chat of ${p.name}?` }) || {}).s;
      if (pick) await openSession(pick, prompt);
      return;
    }
    await newChat(root, prompt, `${p.name} has no agent chat.`);
  };
  const setUpDocs = async (node) => {
    const groups = {};
    for (;;) {
      const label = await vscode.window.showInputBox({ prompt: `Project docs for ${node.p.name}: a group name`, placeHolder: 'Plans', value: Object.keys(groups).length ? '' : 'Docs' });
      if (label === undefined) return;
      if (!label.trim()) break;
      const glob = await vscode.window.showInputBox({ prompt: `"${label}": a file pattern inside ${m.cleanPath(node.r.root || node.p.root)}`, placeHolder: 'docs/plans/*.md', value: '**/*.md' });
      if (glob === undefined) return;
      if (glob.trim()) groups[label.trim()] = glob.trim();
      const more = await vscode.window.showQuickPick(['Done', 'Add another group'], { placeHolder: `${Object.keys(groups).length} group(s) so far` });
      if (more !== 'Add another group') break;
    }
    if (!Object.keys(groups).length) return;
    try {
      m.setProjectDocs(storeHome(), node.p.name, node.r.root || node.p.root, groups);
      vscode.window.showInformationMessage(`Waiting On You: ${node.p.name} now has ${Object.keys(groups).length} doc group(s). See Project Docs.`);
    } catch (err) {
      vscode.window.showErrorMessage(`Waiting On You: ${err.message}`);
    }
    refresh();
    docs.fire();
  };
  const reminderOff = async (node) => {
    try { m.setDocsReminder(storeHome(), node.p.name, node.r.root || node.p.root, false); } catch (err) { vscode.window.showErrorMessage(`Waiting On You: ${err.message}`); }
    refresh();
  };
  reg('waitingOnYou.docsAskAgent', (node) => node && node.r && askAgent(node));
  reg('waitingOnYou.docsSetUp', (node) => node && node.r && setUpDocs(node));
  reg('waitingOnYou.docsReminderOff', (node) => node && node.r && reminderOff(node));
  reg('waitingOnYou.docsReminder', async (node) => {
    if (!node || !node.r) return;
    const hasChat = node.p.sessions.some((e) => e.session.id);
    const pick = await vscode.window.showQuickPick([
      { label: hasChat ? '$(comment-discussion) Ask the agent' : '$(comment-discussion) Ask an agent (start a chat in its folder)', id: 'ask' },
      { label: '$(edit) Set them up myself', id: 'self' },
      { label: '$(bell-slash) Not for this project', id: 'off' },
    ], { placeHolder: `${node.p.name}: add project docs (plans, reports, notes) so they show in Project Docs` });
    if (!pick) return;
    if (pick.id === 'ask') await askAgent(node);
    else if (pick.id === 'self') await setUpDocs(node);
    else await reminderOff(node);
  });

  // 0.2.2 moved folders back to their own section: tell the user once, since VS Code may keep it hidden
  if (!context.globalState.get('foldersSectionShown')) {
    context.globalState.update('foldersSectionShown', true);
    vscode.window.showInformationMessage('Waiting On You: folders (Delayed, Done, Archived and your own) have their own section in the sidebar.', 'Show folders')
      .then((pick) => { if (pick) vscode.commands.executeCommand('waitingOnYou.folders.focus'); });
  }
  reg('waitingOnYou.editFolders', async () => {
    const file = path.join(storeHome(), 'config.json'); // made by the first folder or project
    try { await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(file)); } catch { vscode.window.showInformationMessage('Waiting On You: no config.json yet. Add a folder first.'); }
  });
  reg('waitingOnYou.refresh', () => refresh());
  reg('waitingOnYou.editStyle', () => vscode.commands.executeCommand('workbench.action.openSettings', '@ext:hazho.waiting-on-you style layout'));
  reg('waitingOnYou.refreshDocs', () => docs.fire());
  reg('waitingOnYou.focus', () => vscode.commands.executeCommand('workbench.view.extension.waitingOnYou'));
  reg('waitingOnYou.openStore', () => vscode.commands.executeCommand('revealFileInOS', vscode.Uri.file(path.join(storeHome(), 'sessions'))));
  reg('waitingOnYou.connectClaude', () => connect('claude-code'));
  reg('waitingOnYou.connectCodex', () => connect('codex'));
  reg('waitingOnYou.showSession', (node) => node && node.e && showPreview('session', node.e.session.id));
  reg('waitingOnYou.showItem', (node) => node && node.it && showPreview('item', node.it.id));
  reg('waitingOnYou.openSession', (node) => node && node.e && openSession(node.e.session));
  reg('waitingOnYou.copySessionId', (node) => node && node.e && copyResume(node.e.session));
  // A need with no session: start a chat in its project's folder, or attach it to a session of its project.
  const replyNoSession = async (node) => {
    const it = node.it;
    const prompt = `Re "${it.title}" (${it.key || it.id}): `;
    const root = projectRootOf(node.p, it.project);
    const items = [{ label: '$(comment-discussion) Start a new chat', description: root ? m.cleanPath(root) : 'in this window', id: 'new' }];
    for (const s of projectSessions(it.project)) {
      items.push({ label: `$(link) Attach to ${sessionTitle(s)}`, description: `${STATE_TEXT[m.effectiveState(s)] || ''} ${m.age(s.updated)}`, detail: 'and reply there', s });
    }
    const pick = await vscode.window.showQuickPick(items, { placeHolder: `"${it.title}" has no session: start a chat, or attach it to a session of ${it.project || 'its project'}` });
    if (!pick) return;
    if (pick.id === 'new') { await newChat(root, prompt, `"${it.title}" has no session.`); return; }
    try { m.attachItem(storeHome(), it.id, pick.s.id); } catch (err) { vscode.window.showErrorMessage(`Waiting On You: ${err.message}`); return; }
    refresh();
    await openSession(pick.s, prompt);
  };
  reg('waitingOnYou.reply', (node) => {
    if (!node || !node.it) return undefined;
    if (!node.e.session.id) return replyNoSession(node);
    return openSession(node.e.session, `Re "${node.it.title}" (${node.it.key || node.it.id}): `);
  });
  reg('waitingOnYou.newChat', (node) => node && node.p && newChat(projectRootOf(node.p, node.p.name), '', `${node.p.name} is not this window's folder.`));
  reg('waitingOnYou.done', (node) => resolveNode(node, 'done', false));
  reg('waitingOnYou.choose', async (node) => {
    if (!node || !node.it) return;
    const option = await pickOption(node.it);
    if (option) await resolveNode(node, 'done', false, option);
  });
  reg('waitingOnYou.doneWithNote', (node) => resolveNode(node, 'done', true));
  reg('waitingOnYou.dismiss', (node) => resolveNode(node, 'dismissed', true));
  reg('waitingOnYou.copyKey', (node) => node && node.it && vscode.env.clipboard.writeText(node.it.key || node.it.id));
  reg('waitingOnYou.openRef', async (node) => {
    if (!node || !node.it) return;
    const refs = node.it.refs || [];
    if (!refs.length) return;
    const ref = refs.length === 1 ? refs[0] : await vscode.window.showQuickPick(refs, { placeHolder: 'Open which link?' });
    if (!ref) return;
    const conf = node.p.conf || findConf(node.it.project);
    const url = m.resolveLink(ref, conf);
    if (url) { vscode.env.openExternal(vscode.Uri.parse(url)); return; }
    const parts = /^(.+?)(?::(\d+))?$/.exec(ref);
    const file = path.isAbsolute(parts[1]) ? parts[1] : path.join((conf && conf.root) || '', parts[1]);
    if (fs.existsSync(file)) {
      const doc = await vscode.workspace.openTextDocument(file);
      const line = parts[2] ? Math.max(0, Number(parts[2]) - 1) : 0;
      await vscode.window.showTextDocument(doc, { selection: new vscode.Range(line, 0, line, 0) });
      return;
    }
    vscode.window.showInformationMessage(`Waiting On You: no link rule or file for "${ref}". Add link rules with: waiting-on-you project add NAME ROOT --link REGEX=>URL (${REPO}#projects)`);
  });

  refresh();
}

function deactivate() {}

module.exports = { activate, deactivate };
