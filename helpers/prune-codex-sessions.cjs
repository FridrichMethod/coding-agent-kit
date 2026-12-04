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

// Rollouts under sessions/ and archived_sessions/ last changed before the
// cutoff, oldest first. A linked sessions folder (as in a codex-as account
// home) is followed; links inside it are not.
function expiredRollouts(home, cutoffMs) {
  const found = [];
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
      const match = entry.isFile() && ROLLOUT.exec(entry.name);
      if (!match) continue;
      try {
        const { mtimeMs } = fs.statSync(file);
        if (mtimeMs < cutoffMs) found.push({ id: match[1], file, mtimeMs });
      } catch {
        // Gone since the listing.
      }
    }
  };
  for (const name of ['sessions', 'archived_sessions']) walk(path.join(home, name));
  return found.sort((a, b) => a.mtimeMs - b.mtimeMs);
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

// One pass: `codex delete --force` for each expired session, oldest first,
// until none is left or the budget is spent. Stops when `codex` cannot be
// started. Returns the counts; log gets one line per session.
function prune({ days, env = process.env, nowMs = Date.now(), budgetMs = PASS_BUDGET_MS, codex = 'codex', log = () => {} } = {}) {
  const keep = retentionDays(days);
  const home = codexHome(env);
  const expired = expiredRollouts(home, nowMs - keep * DAY_MS);
  log(`${expired.length} sessions in ${home} unchanged for more than ${keep} days`);
  const result = { deleted: 0, failed: 0, left: 0 };
  const removed = [];
  const started = Date.now();
  for (const [index, { id, file }] of expired.entries()) {
    if (Date.now() - started > budgetMs) {
      result.left = expired.length - index;
      log(`time budget spent; ${result.left} left for the next pass`);
      break;
    }
    const run = spawnSync(codex, ['delete', '--force', id], {
      env,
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
      removed.push(file);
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

module.exports = { DEFAULT_DAYS, claimPass, expiredRollouts, main, prune, retentionDays, stateDir };
if (require.main === module) main();
