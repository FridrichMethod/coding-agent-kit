'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { after, test } = require('node:test');

// A caller's Codex and XDG directories must never reach a fixture run.
for (const key of Object.keys(process.env)) {
  if (key.startsWith('CODING_AGENT_KIT_') || ['CODEX_HOME', 'CODEX_SQLITE_HOME', 'XDG_STATE_HOME'].includes(key)) {
    delete process.env[key];
  }
}

const helper = path.resolve(__dirname, '../helpers/prune-codex-sessions.cjs');
const { DEFAULT_DAYS, claimPass, expiredRollouts, passHome, prune, retentionDays, stateDir } = require(helper);

const DAY = 24 * 60 * 60 * 1000;
const NOW = Date.UTC(2026, 5, 1);
const roots = [];
after(() => roots.forEach((root) => fs.rmSync(root, { recursive: true, force: true })));

function scratch() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'prune-codex-'));
  roots.push(root);
  const home = path.join(root, 'codex');
  fs.mkdirSync(path.join(home, 'sessions'), { recursive: true });
  return { root, home };
}

let serial = 0;
function uuid() {
  serial += 1;
  return `01a07157-0000-7000-8000-${String(serial).padStart(12, '0')}`;
}

// A rollout of a fictitious session, last changed `age` ms before mtimeBase.
function rollout(home, { age, folder = 'sessions/2026/01/02', id = uuid(), suffix = '', mtimeBase = NOW } = {}) {
  const dir = path.join(home, folder);
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `rollout-2026-01-02T03-04-05-${id}${suffix}.jsonl`);
  const meta = { id, timestamp: '2026-01-02T03:04:05.000Z', cwd: '/tmp', originator: 'codex_cli_rs', cli_version: '0.173.0', source: 'cli' };
  fs.writeFileSync(file, `${JSON.stringify({ timestamp: meta.timestamp, type: 'session_meta', payload: meta })}\n`);
  const when = (mtimeBase - age) / 1000;
  fs.utimesSync(file, when, when);
  return { id, file };
}

// A fake `codex` that logs its arguments, and its CODEX_HOME and
// CODEX_SQLITE_HOME to LOG.env, fails for FAKE_CODEX_FAIL and otherwise does
// what `codex delete --force ID` (ID last) does: removes the session's rollout
// and renames a session index without it over $CODEX_HOME/session_index.jsonl,
// which replaces a link there.
function fakeCodex(root) {
  const bin = path.join(root, 'bin');
  fs.mkdirSync(bin, { recursive: true });
  const script = path.join(bin, 'codex');
  fs.writeFileSync(script, [
    '#!/bin/sh',
    'printf \'%s\\n\' "$*" >>"$FAKE_CODEX_LOG"',
    'printf \'%s %s\\n\' "${CODEX_HOME-}" "${CODEX_SQLITE_HOME-}" >>"$FAKE_CODEX_LOG.env"',
    'for id in "$@"; do :; done',
    'if [ "$id" = "${FAKE_CODEX_FAIL-}" ]; then echo \'Error: failed to delete session\' >&2; exit 1; fi',
    'find "$CODEX_HOME/sessions/" "$CODEX_HOME/archived_sessions/" -name "rollout-*-$id*.jsonl" -exec rm -f {} + 2>/dev/null',
    'index="$CODEX_HOME/session_index.jsonl"',
    'if [ -f "$index" ]; then grep -v -F "$id" "$index" >"$index.new"; mv -f "$index.new" "$index"; fi',
    'echo "Deleted session $id."',
    '',
  ].join('\n'), { mode: 0o755 });
  const log = path.join(root, 'codex.log');
  return { bin, script, log, env: `${log}.env` };
}

// The arguments of a delete from an account home before the session ID: the
// shared home's auth.json is the root login, which such a delete must not use.
const ACCOUNT_DELETE = '-c cli_auth_credentials_store="ephemeral" delete --force';

// A codex-as account home of SHARED, as lib/codex-as/layout.py makes it:
// SHARED/accounts/NAME with the marker and absolute links into SHARED.
const ACCOUNT_LINKS = ['sessions', 'archived_sessions', 'session_index.jsonl', 'history.jsonl'];
function accountHome(shared, name = 'work') {
  const home = path.join(shared, 'accounts', name);
  fs.mkdirSync(home, { recursive: true, mode: 0o700 });
  fs.writeFileSync(path.join(home, 'codex-as.initialized'), 'codex-as v2\n', { mode: 0o600 });
  for (const dir of ['sessions', 'archived_sessions']) fs.mkdirSync(path.join(shared, dir), { recursive: true });
  for (const file of ['session_index.jsonl', 'history.jsonl']) {
    if (!fs.existsSync(path.join(shared, file))) fs.writeFileSync(path.join(shared, file), '');
  }
  for (const entry of ACCOUNT_LINKS) fs.symlinkSync(path.join(shared, entry), path.join(home, entry));
  return home;
}

function indexOf(...sessions) {
  return sessions.map(({ id }) => `${JSON.stringify({ id, thread_name: 'fictitious', updated_at: '2026-01-02T03:04:05Z' })}\n`).join('');
}

function calls(log) {
  return fs.existsSync(log) ? fs.readFileSync(log, 'utf8').trim().split('\n') : [];
}

test('the retention is a positive whole number of days, 90 by default', () => {
  assert.equal(DEFAULT_DAYS, 90);
  assert.equal(retentionDays(undefined), 90);
  assert.equal(retentionDays(1), 1);
  for (const bad of [0, -1, 1.5, '90', Number.NaN, null]) {
    assert.throws(() => retentionDays(bad), /days must be a positive integer/);
  }
});

test('the state folder follows XDG_STATE_HOME', () => {
  assert.equal(stateDir({ XDG_STATE_HOME: '/state' }), path.join('/state', 'coding-agent-kit', 'prune-codex-sessions'));
  assert.equal(stateDir({}), path.join(os.homedir(), '.local', 'state', 'coding-agent-kit', 'prune-codex-sessions'));
});

test('expired rollouts: only rollout names past the cutoff, archived ones too, oldest first', () => {
  const { home } = scratch();
  const old = rollout(home, { age: 100 * DAY });
  const older = rollout(home, { age: 200 * DAY, folder: 'archived_sessions' });
  const forked = rollout(home, { age: 95 * DAY, suffix: `_${uuid()}` });
  rollout(home, { age: 10 * DAY });
  const stray = path.join(home, 'sessions/2026/01/02/.ruff_cache/CACHEDIR.TAG');
  fs.mkdirSync(path.dirname(stray), { recursive: true });
  fs.writeFileSync(stray, '');
  fs.utimesSync(stray, 0, 0);
  fs.writeFileSync(path.join(home, 'sessions/2026/01/02/rollout-not-a-session.jsonl'), '');
  const found = expiredRollouts(home, NOW - 90 * DAY);
  assert.deepEqual(found.map(({ id }) => id), [older.id, old.id, forked.id]);
});

test('expired rollouts: a session counts by its newest rollout, and once', () => {
  const { home } = scratch();
  const used = rollout(home, { age: 200 * DAY });
  rollout(home, { age: DAY, id: used.id, suffix: `_${uuid()}`, folder: 'sessions/2026/05/31' });
  const unused = rollout(home, { age: 200 * DAY });
  rollout(home, { age: 100 * DAY, id: unused.id, suffix: `_${uuid()}`, folder: 'archived_sessions' });
  assert.deepEqual(expiredRollouts(home, NOW - 90 * DAY).map(({ id, files }) => [id, files.length]), [[unused.id, 2]]);
});

test('a pass keeps a session used or reverted, and passes over one deleted, while it deletes others', () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const first = rollout(home, { age: 120 * DAY });
  const used = rollout(home, { age: 110 * DAY });
  // A revert leaves the listed rollout as it is and starts another one.
  const reverted = rollout(home, { age: 105 * DAY });
  const gone = rollout(home, { age: 100 * DAY });
  fs.appendFileSync(codex.script, `touch '${used.file}' '${reverted.file.replace(/\.jsonl$/, `_${uuid()}.jsonl`)}'; rm -f '${gone.file}'\n`);
  const lines = [];
  const result = prune({ days: 90, nowMs: NOW, codex: codex.script, env: { ...process.env, CODEX_HOME: home, FAKE_CODEX_LOG: codex.log }, log: (line) => lines.push(line) });
  assert.deepEqual(result, { deleted: 1, failed: 0, left: 0 });
  assert.deepEqual(calls(codex.log), [`delete --force ${first.id}`]);
  assert.ok(fs.existsSync(used.file) && fs.existsSync(reverted.file));
  assert.deepEqual(lines.slice(2, 5), [used, reverted, gone].map(({ id }) => `kept ${id}: changed or gone since the listing`));
});

test('expired rollouts: a linked sessions folder is followed, links inside it are not', () => {
  const { root, home } = scratch();
  const shared = path.join(root, 'shared');
  const kept = rollout(shared, { age: 100 * DAY });
  const account = path.join(root, 'account');
  fs.mkdirSync(account);
  fs.symlinkSync(path.join(shared, 'sessions'), path.join(account, 'sessions'));
  fs.symlinkSync(path.join(home, 'sessions'), path.join(shared, 'sessions', 'elsewhere'));
  rollout(home, { age: 100 * DAY });
  assert.deepEqual(expiredRollouts(account, NOW - 90 * DAY).map(({ id }) => id), [kept.id]);
  assert.deepEqual(expiredRollouts(path.join(root, 'missing'), NOW), []);
});

test('a pass deletes expired sessions through codex, keeps recent ones and empties old date folders', () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const old = rollout(home, { age: 100 * DAY, folder: 'sessions/2025/12/01' });
  const failing = rollout(home, { age: 120 * DAY, folder: 'sessions/2025/11/01' });
  const crowded = rollout(home, { age: 105 * DAY, folder: 'sessions/2025/10/01' });
  fs.writeFileSync(path.join(home, 'sessions/2025/10/01/notes.txt'), '');
  const recent = rollout(home, { age: DAY });
  const lines = [];
  const result = prune({
    days: 90,
    nowMs: NOW,
    codex: codex.script,
    env: { ...process.env, CODEX_HOME: home, FAKE_CODEX_LOG: codex.log, FAKE_CODEX_FAIL: failing.id },
    log: (line) => lines.push(line),
  });
  assert.deepEqual(result, { deleted: 2, failed: 1, left: 0 });
  assert.deepEqual(calls(codex.log), [failing.id, crowded.id, old.id].map((id) => `delete --force ${id}`));
  assert.ok(!fs.existsSync(old.file) && !fs.existsSync(crowded.file));
  assert.ok(fs.existsSync(failing.file) && fs.existsSync(recent.file));
  assert.ok(!fs.existsSync(path.join(home, 'sessions/2025/12')));
  assert.ok(fs.existsSync(path.join(home, 'sessions/2025/10/01/notes.txt')));
  assert.ok(fs.existsSync(path.join(home, 'sessions')));
  assert.equal(lines[0], `3 sessions in ${home} unchanged for more than 90 days`);
  assert.ok(lines.includes(`failed ${failing.id}: Error: failed to delete session`));
  assert.equal(lines.at(-1), 'deleted 2, failed 1, left 0');
});

test('a pass stops when codex cannot be started or its time budget is spent', () => {
  const { root, home } = scratch();
  rollout(home, { age: 100 * DAY });
  rollout(home, { age: 100 * DAY });
  const lines = [];
  const missing = path.join(root, 'no-such-codex');
  const env = { ...process.env, CODEX_HOME: home };
  assert.deepEqual(prune({ days: 90, nowMs: NOW, codex: missing, env, log: (line) => lines.push(line) }),
    { deleted: 0, failed: 0, left: 2 });
  assert.ok(lines.includes(`cannot run ${missing}: not found on PATH`));
  const codex = fakeCodex(root);
  assert.deepEqual(prune({ days: 90, nowMs: NOW, codex: codex.script, budgetMs: -1, env: { ...env, FAKE_CODEX_LOG: codex.log } }),
    { deleted: 0, failed: 0, left: 2 });
  assert.deepEqual(calls(codex.log), []);
});

test('the pass home: a codex-as account home maps to the codex home its links name, however it is spelled', () => {
  const { root, home } = scratch();
  assert.deepEqual(passHome(home), { home });
  const missing = path.join(root, 'missing');
  assert.deepEqual(passHome(missing), { home: missing });
  const account = accountHome(home);
  assert.deepEqual(passHome(account), { account, home });
  const alias = path.join(root, 'alias');
  fs.symlinkSync(account, alias);
  assert.deepEqual(passHome(alias), { account: alias, home });
  // A codex_home configured through a linked parent: its links name it that way.
  fs.mkdirSync(path.join(root, 'data', 'codex'), { recursive: true });
  fs.symlinkSync(path.join(root, 'data'), path.join(root, 'linked'));
  const spelled = path.join(root, 'linked', 'codex');
  const other = accountHome(spelled, 'other');
  assert.deepEqual(passHome(other), { account: other, home: spelled });
});

test('a pass from a codex-as account home deletes through the shared codex home and keeps the account links', () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const account = accountHome(home);
  const old = rollout(home, { age: 100 * DAY });
  const archived = rollout(home, { age: 120 * DAY, folder: 'archived_sessions' });
  const recent = rollout(home, { age: DAY });
  fs.writeFileSync(path.join(home, 'session_index.jsonl'), indexOf(old, archived, recent));
  const sqlite = path.join(root, 'sqlite');
  const lines = [];
  const result = prune({
    days: 90,
    nowMs: NOW,
    codex: codex.script,
    env: { ...process.env, CODEX_HOME: account, CODEX_SQLITE_HOME: sqlite, FAKE_CODEX_LOG: codex.log },
    log: (line) => lines.push(line),
  });
  assert.deepEqual(result, { deleted: 2, failed: 0, left: 0 });
  assert.deepEqual(calls(codex.log), [archived.id, old.id].map((id) => `${ACCOUNT_DELETE} ${id}`));
  assert.deepEqual(calls(codex.env), [`${home} ${sqlite}`, `${home} ${sqlite}`]);
  assert.ok(!fs.existsSync(old.file) && !fs.existsSync(archived.file) && fs.existsSync(recent.file));
  for (const name of ACCOUNT_LINKS) assert.equal(fs.readlinkSync(path.join(account, name)), path.join(home, name), name);
  assert.deepEqual(fs.readdirSync(account).sort(), [...ACCOUNT_LINKS, 'codex-as.initialized'].sort());
  assert.equal(fs.readFileSync(path.join(home, 'session_index.jsonl'), 'utf8'), indexOf(recent));
  assert.deepEqual(lines.slice(0, 2), [
    `${account} is a codex-as account home; deleting through its shared codex home ${home}`,
    `2 sessions in ${home} unchanged for more than 90 days`,
  ]);
  assert.equal(lines.at(-1), 'deleted 2, failed 0, left 0');
});

test('a pass from a codex-as account home whose links codex-as did not make deletes nothing', () => {
  const replace = (account, name, make) => {
    fs.unlinkSync(path.join(account, name));
    make(path.join(account, name));
    return path.join(account, name);
  };
  const cases = {
    'an index file of its own': (home, account) => replace(account, 'session_index.jsonl', (file) => fs.writeFileSync(file, '')),
    'no sessions link': (home, account) => replace(account, 'sessions', () => {}),
    'a sessions folder of its own': (home, account) => replace(account, 'sessions', (dir) => fs.mkdirSync(dir)),
    'a sessions link into another folder': (home, account) => replace(account, 'sessions', (link) => fs.symlinkSync(path.join(home, 'elsewhere', 'sessions'), link)),
    'an archived_sessions link to another name': (home, account) => replace(account, 'archived_sessions', (link) => fs.symlinkSync(path.join(home, 'archive'), link)),
    'a relative link': (home, account) => replace(account, 'archived_sessions', (link) => fs.symlinkSync('../../archived_sessions', link)),
  };
  for (const [label, damage] of Object.entries(cases)) {
    const { root, home } = scratch();
    const codex = fakeCodex(root);
    const account = accountHome(home);
    const old = rollout(home, { age: 100 * DAY });
    const link = damage(home, account);
    const lines = [];
    const result = prune({ days: 90, nowMs: NOW, codex: codex.script, env: { ...process.env, CODEX_HOME: account, FAKE_CODEX_LOG: codex.log }, log: (line) => lines.push(line) });
    assert.deepEqual(result, { deleted: 0, failed: 0, left: 0 }, label);
    assert.deepEqual(calls(codex.log), [], label);
    assert.ok(fs.existsSync(old.file), label);
    assert.deepEqual(lines, [`codex-as account home ${account}: ${link} is not the link codex-as made into the shared codex home; no session deleted`], label);
  }
});

test('a pass from a codex-as account home that the home its links lead to does not hold deletes nothing', () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const old = rollout(home, { age: 100 * DAY });
  const moved = path.join(root, 'other', 'accounts', 'work');
  fs.mkdirSync(path.dirname(moved), { recursive: true });
  fs.renameSync(accountHome(home), moved);
  const env = { ...process.env, CODEX_HOME: moved, FAKE_CODEX_LOG: codex.log };
  const skipped = [`codex-as account home ${moved}: it is not an account home of ${home}; no session deleted`];
  let lines = [];
  assert.deepEqual(prune({ days: 90, nowMs: NOW, codex: codex.script, env, log: (line) => lines.push(line) }), { deleted: 0, failed: 0, left: 0 });
  assert.deepEqual(lines, skipped);
  // Another folder of the same name there is another account.
  fs.mkdirSync(path.join(home, 'accounts', 'work'));
  lines = [];
  assert.deepEqual(prune({ days: 90, nowMs: NOW, codex: codex.script, env, log: (line) => lines.push(line) }), { deleted: 0, failed: 0, left: 0 });
  assert.deepEqual(lines, skipped);
  assert.deepEqual(calls(codex.log), []);
  assert.ok(fs.existsSync(old.file));
});

test('a pass from a home that is no codex-as account home keeps its CODEX_HOME', () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const run = (codexHome) => {
    rollout(home, { age: 100 * DAY });
    const lines = [];
    const env = { ...process.env, CODEX_HOME: codexHome, FAKE_CODEX_LOG: codex.log };
    assert.deepEqual(prune({ days: 90, nowMs: NOW, codex: codex.script, env, log: (line) => lines.push(line) }), { deleted: 1, failed: 0, left: 0 }, codexHome);
    assert.equal(lines[0], `1 sessions in ${codexHome} unchanged for more than 90 days`);
  };
  // The marker that an earlier codex-as left in the codex home itself.
  fs.writeFileSync(path.join(home, 'codex-as.initialized'), 'codex-as v1\n');
  run(home);
  // Linked like an account home, but outside an accounts folder, or without the marker.
  const plain = path.join(root, 'plain');
  const unmarked = path.join(root, 'accounts', 'unmarked');
  for (const dir of [plain, unmarked]) {
    fs.mkdirSync(dir, { recursive: true });
    for (const name of ['sessions', 'archived_sessions', 'session_index.jsonl']) fs.symlinkSync(path.join(home, name), path.join(dir, name));
  }
  fs.writeFileSync(path.join(plain, 'codex-as.initialized'), 'codex-as v2\n');
  run(plain);
  run(unmarked);
  assert.deepEqual(calls(codex.env).map((line) => line.split(' ')[0]), [home, plain, unmarked]);
  assert.deepEqual(calls(codex.log).map((line) => line.split(' ').slice(0, -1).join(' ')), Array(3).fill('delete --force'));
});

test('a pass is due once a day', () => {
  const { root } = scratch();
  const dir = path.join(root, 'state', 'prune');
  assert.equal(claimPass(dir, NOW), true);
  assert.equal(fs.statSync(dir).mode & 0o777, 0o700);
  assert.equal(fs.statSync(path.join(dir, 'last-run')).mode & 0o777, 0o600);
  assert.equal(claimPass(dir, NOW + DAY - 1), false);
  assert.equal(claimPass(dir, NOW + DAY), true);
});

function hook(root, home, codex, days, extra = {}) {
  const call = days === undefined ? 'main()' : `main({ days: ${JSON.stringify(days)} })`;
  return spawnSync(process.execPath, ['-e', `require(${JSON.stringify(helper)}).${call}`], {
    env: {
      ...process.env,
      HOME: path.join(root, 'home'),
      XDG_STATE_HOME: path.join(root, 'state'),
      CODEX_HOME: home,
      PATH: `${codex.bin}${path.delimiter}${process.env.PATH}`,
      FAKE_CODEX_LOG: codex.log,
      ...extra,
    },
    encoding: 'utf8',
    timeout: 20000,
  });
}

function lastRun(root) {
  const logFile = path.join(root, 'state', 'coding-agent-kit', 'prune-codex-sessions', 'last-run.log');
  return fs.readFileSync(logFile, 'utf8').trim().split('\n').map((line) => line.slice(line.indexOf(' ') + 1));
}

test('the hook prints nothing, logs its pass and runs again only a day later', { skip: process.platform === 'win32' }, () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const old = rollout(home, { age: 100 * DAY, mtimeBase: Date.now() });
  const kept = rollout(home, { age: 30 * DAY, mtimeBase: Date.now() });
  const first = hook(root, home, codex, 90);
  assert.equal(first.status, 0, first.stderr);
  assert.equal(first.stdout, '');
  assert.equal(first.stderr, '');
  assert.deepEqual(calls(codex.log), [`delete --force ${old.id}`]);
  assert.ok(fs.existsSync(kept.file));
  const logFile = path.join(root, 'state', 'coding-agent-kit', 'prune-codex-sessions', 'last-run.log');
  assert.match(fs.readFileSync(logFile, 'utf8'), /deleted 1, failed 0, left 0\n$/);
  rollout(home, { age: 100 * DAY, mtimeBase: Date.now() });
  const second = hook(root, home, codex);
  assert.equal(second.status, 0, second.stderr);
  assert.deepEqual(calls(codex.log), [`delete --force ${old.id}`]);
});

test('the hook in a codex-as account home deletes through the shared codex home', { skip: process.platform === 'win32' }, () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const account = accountHome(home);
  const old = rollout(home, { age: 100 * DAY, mtimeBase: Date.now() });
  const kept = rollout(home, { age: 30 * DAY, mtimeBase: Date.now() });
  fs.writeFileSync(path.join(home, 'session_index.jsonl'), indexOf(old, kept));
  const sqlite = path.join(root, 'sqlite');
  const run = hook(root, account, codex, 90, { CODEX_SQLITE_HOME: sqlite });
  assert.equal(run.status, 0, run.stderr);
  assert.equal(run.stdout, '');
  assert.equal(run.stderr, '');
  assert.deepEqual(calls(codex.log), [`${ACCOUNT_DELETE} ${old.id}`]);
  assert.deepEqual(calls(codex.env), [`${home} ${sqlite}`]);
  assert.equal(fs.readlinkSync(path.join(account, 'session_index.jsonl')), path.join(home, 'session_index.jsonl'));
  assert.equal(fs.readFileSync(path.join(home, 'session_index.jsonl'), 'utf8'), indexOf(kept));
  assert.deepEqual(lastRun(root), [
    `${account} is a codex-as account home; deleting through its shared codex home ${home}`,
    `1 sessions in ${home} unchanged for more than 90 days`,
    `deleted ${old.id}`,
    'deleted 1, failed 0, left 0',
  ]);
});

test('the hook refuses a retention that is not a positive whole number of days', { skip: process.platform === 'win32' }, () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const run = hook(root, home, codex, '90');
  assert.equal(run.status, 1);
  assert.equal(run.stdout, '');
  assert.equal(run.stderr, 'prune-codex-sessions: days must be a positive integer, not "90"\n');
  assert.ok(!fs.existsSync(path.join(root, 'state', 'coding-agent-kit')));
});

// The installed Codex, when present, deletes fictitious sessions in a
// temporary home, offline: every proxy variable names the closed port
// 127.0.0.1:9. The real home is never used, not even by the version probe,
// which would otherwise leave Codex's helper folder in it.
function installedCodex() {
  if (process.platform === 'win32') return 'POSIX only';
  const { root, home } = scratch();
  const run = spawnSync('codex', ['--version'], { encoding: 'utf8', timeout: 20000, env: offline(root, { CODEX_HOME: home }) });
  return run.status === 0 ? false : 'installed Codex not found';
}
const realCodex = installedCodex();

function offline(root, env) {
  fs.mkdirSync(path.join(root, 'home'));
  const proxy = 'http://127.0.0.1:9';
  const proxies = { HTTPS_PROXY: proxy, HTTP_PROXY: proxy, ALL_PROXY: proxy, https_proxy: proxy, http_proxy: proxy, all_proxy: proxy };
  return { ...process.env, ...proxies, NO_PROXY: '127.0.0.1,localhost', no_proxy: '127.0.0.1,localhost', HOME: path.join(root, 'home'), ...env };
}

test('the installed codex deletes an expired session of a temporary home', { skip: realCodex }, () => {
  const { root, home } = scratch();
  const old = rollout(home, { age: 100 * DAY, mtimeBase: Date.now() });
  const kept = rollout(home, { age: DAY, mtimeBase: Date.now() });
  const result = prune({ days: 90, env: offline(root, { CODEX_HOME: home }) });
  assert.deepEqual(result, { deleted: 1, failed: 0, left: 0 });
  assert.ok(!fs.existsSync(old.file));
  assert.ok(fs.existsSync(kept.file));
});

// Each delete there asks for the in-memory credential store, which the
// installed Codex must accept: it fails a delete that names an unknown store.
test('the installed codex deletes through the shared home of a temporary codex-as account and keeps its links', { skip: realCodex }, () => {
  const { root, home } = scratch();
  const account = accountHome(home);
  const old = rollout(home, { age: 100 * DAY, mtimeBase: Date.now() });
  const archived = rollout(home, { age: 120 * DAY, folder: 'archived_sessions', mtimeBase: Date.now() });
  const kept = rollout(home, { age: DAY, mtimeBase: Date.now() });
  fs.writeFileSync(path.join(home, 'session_index.jsonl'), indexOf(old, archived, kept));
  const result = prune({ days: 90, env: offline(root, { CODEX_HOME: account, CODEX_SQLITE_HOME: home }) });
  assert.deepEqual(result, { deleted: 2, failed: 0, left: 0 });
  assert.ok(!fs.existsSync(old.file) && !fs.existsSync(archived.file) && fs.existsSync(kept.file));
  for (const name of ACCOUNT_LINKS) assert.equal(fs.readlinkSync(path.join(account, name)), path.join(home, name), name);
  assert.deepEqual(fs.readdirSync(account).sort(), [...ACCOUNT_LINKS, 'codex-as.initialized'].sort());
  const index = fs.readFileSync(path.join(home, 'session_index.jsonl'), 'utf8');
  assert.ok(!index.includes(old.id) && !index.includes(archived.id) && index.includes(kept.id), index);
});
