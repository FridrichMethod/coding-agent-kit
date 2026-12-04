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
const { DEFAULT_DAYS, claimPass, expiredRollouts, prune, retentionDays, stateDir } = require(helper);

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

// A fake `codex` that logs its arguments, fails for FAKE_CODEX_FAIL and
// otherwise removes the session's rollout, as `codex delete --force` does.
function fakeCodex(root) {
  const bin = path.join(root, 'bin');
  fs.mkdirSync(bin, { recursive: true });
  const script = path.join(bin, 'codex');
  fs.writeFileSync(script, [
    '#!/bin/sh',
    'printf \'%s\\n\' "$*" >>"$FAKE_CODEX_LOG"',
    'if [ "$3" = "${FAKE_CODEX_FAIL-}" ]; then echo \'Error: failed to delete session\' >&2; exit 1; fi',
    'find "$CODEX_HOME/sessions/" "$CODEX_HOME/archived_sessions/" -name "rollout-*-$3*.jsonl" -exec rm -f {} + 2>/dev/null',
    'echo "Deleted session $3."',
    '',
  ].join('\n'), { mode: 0o755 });
  return { bin, script, log: path.join(root, 'codex.log') };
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

test('a pass is due once a day', () => {
  const { root } = scratch();
  const dir = path.join(root, 'state', 'prune');
  assert.equal(claimPass(dir, NOW), true);
  assert.equal(fs.statSync(dir).mode & 0o777, 0o700);
  assert.equal(fs.statSync(path.join(dir, 'last-run')).mode & 0o777, 0o600);
  assert.equal(claimPass(dir, NOW + DAY - 1), false);
  assert.equal(claimPass(dir, NOW + DAY), true);
});

function hook(root, home, codex, days) {
  const call = days === undefined ? 'main()' : `main({ days: ${JSON.stringify(days)} })`;
  return spawnSync(process.execPath, ['-e', `require(${JSON.stringify(helper)}).${call}`], {
    env: {
      ...process.env,
      HOME: path.join(root, 'home'),
      XDG_STATE_HOME: path.join(root, 'state'),
      CODEX_HOME: home,
      PATH: `${codex.bin}${path.delimiter}${process.env.PATH}`,
      FAKE_CODEX_LOG: codex.log,
    },
    encoding: 'utf8',
    timeout: 20000,
  });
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

test('the hook refuses a retention that is not a positive whole number of days', { skip: process.platform === 'win32' }, () => {
  const { root, home } = scratch();
  const codex = fakeCodex(root);
  const run = hook(root, home, codex, '90');
  assert.equal(run.status, 1);
  assert.equal(run.stdout, '');
  assert.equal(run.stderr, 'prune-codex-sessions: days must be a positive integer, not "90"\n');
  assert.ok(!fs.existsSync(path.join(root, 'state', 'coding-agent-kit')));
});

// The installed Codex, when present, deletes a fictitious session in a
// temporary home; the real home is never used.
function installedCodex() {
  const run = spawnSync('codex', ['--version'], { encoding: 'utf8', timeout: 20000 });
  return run.status === 0 ? '' : 'installed Codex not found';
}

test('the installed codex deletes an expired session of a temporary home', { skip: process.platform === 'win32' ? 'POSIX only' : installedCodex() || false }, () => {
  const { root, home } = scratch();
  fs.mkdirSync(path.join(root, 'home'));
  const old = rollout(home, { age: 100 * DAY, mtimeBase: Date.now() });
  const kept = rollout(home, { age: DAY, mtimeBase: Date.now() });
  const result = prune({ days: 90, env: { ...process.env, HOME: path.join(root, 'home'), CODEX_HOME: home } });
  assert.deepEqual(result, { deleted: 1, failed: 0, left: 0 });
  assert.ok(!fs.existsSync(old.file));
  assert.ok(fs.existsSync(kept.file));
});
