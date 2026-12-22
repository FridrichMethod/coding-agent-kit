'use strict';

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

// Codex keeps every session until someone deletes it. This helper deletes the
// sessions whose rollout has not changed for DAYS days, as Claude Code's
// cleanupPeriodDays does for its transcripts, and has `codex delete` remove
// each one, so Codex's own records go with the file. It runs as an async
// Codex SessionStart hook: Codex starts it in the background, and it does at
// most one pass a day, bounded in time.

const DEFAULT_DAYS = 90;
const DAY_MS = 24 * 60 * 60 * 1000;
const PASS_BUDGET_MS = 5 * 60 * 1000;
const DELETE_TIMEOUT_MS = 60 * 1000;
// A rollout's name, as codex-as reads it (lib/codex-as/usage.py): the first
// UUID is the thread's.
const ROLLOUT = /^rollout-[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}-[0-9]{2}-[0-9]{2}-([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?:_[0-9a-f-]{36})?\.jsonl$/;

function retentionDays(value) {
  const days = value === undefined ? DEFAULT_DAYS : value;
  if (!Number.isInteger(days) || days < 1) {
    throw new Error(`days must be a positive integer, not ${JSON.stringify(value)}`);
  }
  return days;
}

function stateDir(env = process.env) {
  const base = env.XDG_STATE_HOME || path.join(os.homedir(), '.local', 'state');
  return path.join(base, 'coding-agent-kit', 'prune-codex-sessions');
}

function codexHome(env = process.env) {
  return env.CODEX_HOME || path.join(os.homedir(), '.codex');
}

// A codex-as account home (lib/codex-as/layout.py) is <codex_home>/accounts/NAME
// with this marker, and shares these with <codex_home> through absolute links
// named after their targets.
const ACCOUNT_MARKER = 'codex-as.initialized';
const ACCOUNT_LINKS = ['session_index.jsonl', 'sessions', 'archived_sessions'];

// The home a pass works in. `codex delete` rewrites session_index.jsonl by
// renaming a new file over it, which in a codex-as account home replaces the
// link to the shared index with a file of the account's own. So a pass that
// starts in an account home works in the shared codex home its links lead to
// ({ account, home }), and in none ({ account, skip }) when they are not the
// links codex-as made. Any other home is used as it is ({ home }).
function passHome(home) {
  let real;
  try {
    real = fs.realpathSync(home);
    if (path.basename(path.dirname(real)) !== 'accounts') return { home };
    fs.lstatSync(path.join(real, ACCOUNT_MARKER));
  } catch {
    return { home };
  }
  let shared;
  for (const name of ACCOUNT_LINKS) {
    const link = path.join(home, name);
    let target = null;
    try {
      target = fs.readlinkSync(link);
    } catch {
      // Missing, or not a link.
    }
    if (target === null || !path.isAbsolute(target) || path.basename(target) !== name
      || (shared !== undefined && path.dirname(target) !== shared)) {
      return { account: home, skip: `${link} is not the link codex-as made into the shared codex home` };
    }
    shared = path.dirname(target);
  }
  try {
    if (fs.realpathSync(path.join(shared, 'accounts', path.basename(real))) === real) return { account: home, home: shared };
  } catch {
    // No such account there.
  }
  return { account: home, skip: `it is not an account home of ${shared}` };
}

// Sessions (only the one with the ID ONLY, if given) whose rollouts under
// sessions/ and archived_sessions/ all last changed before the cutoff, oldest
// first. Each time its history is reverted, a session gets a further rollout,
// and Codex never writes the earlier ones again. A linked sessions folder is
// followed; links inside it are not.
function expiredRollouts(home, cutoffMs, only) {
  const found = new Map();
  const walk = (dir) => {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const entry of entries) {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(file);
        continue;
      }
      const id = entry.isFile() && ROLLOUT.exec(entry.name)?.[1];
      if (!id || (only && id !== only)) continue;
      const session = found.get(id) || { id, files: [], mtimeMs: 0 };
      session.files.push(file);
      try {
        session.mtimeMs = Math.max(session.mtimeMs, fs.statSync(file).mtimeMs);
      } catch {
        session.mtimeMs = Infinity; // Gone since the listing, or unreadable: not known to be old.
      }
      found.set(id, session);
    }
  };
  for (const name of ['sessions', 'archived_sessions']) walk(path.join(home, name));
  return [...found.values()].filter(({ mtimeMs }) => mtimeMs < cutoffMs).sort((a, b) => a.mtimeMs - b.mtimeMs);
}

// Removes the date folders under sessions/ that a pass left empty.
function removeEmptyParents(home, files) {
  const sessions = path.join(home, 'sessions');
  for (let dir of new Set(files.map((file) => path.dirname(file)))) {
    while (dir.startsWith(sessions + path.sep)) {
      try {
        fs.rmdirSync(dir);
      } catch {
        break;
      }
      dir = path.dirname(dir);
    }
  }
}

// The shared codex home's auth.json is the root login of native Codex and its
// desktop and IDE clients, which codex-as never reads or changes. A delete
// needs no login, so one that runs there for an account keeps its credentials
// in memory only: it loads, refreshes and writes no auth.json.
const NO_STORED_LOGIN = ['-c', 'cli_auth_credentials_store="ephemeral"'];

// One pass in the home passHome picks: `codex delete --force` for each expired
// session, oldest first, until none is left or the budget is spent, with ENV
// (from an account home, with CODEX_HOME set to the shared home and no stored
// login). Stops when `codex` cannot be started. Returns the counts; log gets
// one line per session.
function prune({ days, env = process.env, nowMs = Date.now(), budgetMs = PASS_BUDGET_MS, codex = 'codex', log = () => {} } = {}) {
  const keep = retentionDays(days);
  const target = passHome(codexHome(env));
  if (target.skip) {
    log(`codex-as account home ${target.account}: ${target.skip}; no session deleted`);
    return { deleted: 0, failed: 0, left: 0 };
  }
  const { home } = target;
  if (target.account) log(`${target.account} is a codex-as account home; deleting through its shared codex home ${home}`);
  const deleteEnv = target.account ? { ...env, CODEX_HOME: home } : env;
  const deleteArgs = target.account ? [...NO_STORED_LOGIN, 'delete', '--force'] : ['delete', '--force'];
  const cutoffMs = nowMs - keep * DAY_MS;
  const expired = expiredRollouts(home, cutoffMs);
  log(`${expired.length} sessions in ${home} unchanged for more than ${keep} days`);
  const result = { deleted: 0, failed: 0, left: 0 };
  const removed = [];
  const started = Date.now();
  for (const [index, { id }] of expired.entries()) {
    if (Date.now() - started > budgetMs) {
      result.left = expired.length - index;
      log(`time budget spent; ${result.left} left for the next pass`);
      break;
    }
    // The deletes before this one can take minutes, and Codex's shared app
    // server deletes a session that is open.
    const [session] = expiredRollouts(home, cutoffMs, id);
    if (!session) {
      log(`kept ${id}: changed or gone since the listing`);
      continue;
    }
    const run = spawnSync(codex, [...deleteArgs, id], {
      env: deleteEnv,
      stdio: ['ignore', 'pipe', 'pipe'],
      encoding: 'utf8',
      timeout: DELETE_TIMEOUT_MS,
    });
    if (run.error?.code === 'ENOENT') {
      result.left = expired.length - index;
      log(`cannot run ${codex}: not found on PATH`);
      break;
    }
    if (run.status === 0) {
      result.deleted += 1;
      removed.push(...session.files);
      log(`deleted ${id}`);
    } else {
      result.failed += 1;
      const error = (run.stderr || '').split('\n').find((line) => line.startsWith('Error'));
      log(`failed ${id}: ${(run.error?.message || error || `exit ${run.status}`).trim()}`);
    }
  }
  removeEmptyParents(home, removed);
  log(`deleted ${result.deleted}, failed ${result.failed}, left ${result.left}`);
  return result;
}

// Whether a pass is due (none started in the last day); if so, records that
// one starts now. Two sessions that start together may both run one, which
// costs only failed deletes of the same sessions.
function claimPass(dir, nowMs) {
  const stamp = path.join(dir, 'last-run');
  try {
    if (nowMs - fs.statSync(stamp).mtimeMs < DAY_MS) return false;
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  fs.writeFileSync(stamp, `${new Date(nowMs).toISOString()}\n`, { mode: 0o600 });
  fs.utimesSync(stamp, nowMs / 1000, nowMs / 1000);
  return true;
}

// The hook. Writes nothing to stdout; the pass goes to last-run.log.
function main(options = {}) {
  try {
    if (process.platform === 'win32') return;
    const days = retentionDays(options.days);
    const dir = stateDir();
    if (!claimPass(dir, Date.now())) return;
    const logFile = path.join(dir, 'last-run.log');
    fs.writeFileSync(logFile, '', { mode: 0o600 });
    prune({ days, log: (line) => fs.appendFileSync(logFile, `${new Date().toISOString()} ${line}\n`) });
  } catch (error) {
    process.stderr.write(`prune-codex-sessions: ${error.message}\n`);
    process.exitCode = 1;
  }
}

module.exports = { DEFAULT_DAYS, claimPass, expiredRollouts, main, passHome, prune, retentionDays, stateDir };
if (require.main === module) main();
