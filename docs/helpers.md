# Claude Code helpers

Three Node helpers in `helpers/` extend Claude Code: a status line
(`statusline.cjs`), terminal notifications (`notify.cjs`) and a Git hook
guard (`check-git-hooks.cjs`). They need Node.js 22 or newer and nothing from
npm; Git is optional for the status line.
[Wiring the helpers](#wiring-the-helpers) shows how they go into Claude
Code's `settings.json`. A fourth, `prune-codex-sessions.cjs`, is a Codex hook
that deletes old Codex sessions ([Codex session cleanup](#codex-session-cleanup)).

## Status line

Shows the active model, reported effort, project and Git branch (or detached
commit), context usage, the tokens the session has used, estimated session
cost, and the 5-hour and weekly rate limits left. For example:

```text
Opus | xhigh | coding-agent-kit (main) | ctx 38% | 13.7M used | ~$1.23 | 5h 88% left | weekly 58% left
```

The limit segments use Claude's native `rate_limits.five_hour` and
`rate_limits.seven_day` data and show 100 minus the rounded consumed
percentage, as Codex shows its limits; each is omitted when its window is
absent or invalid, and a valid full limit shows `0% left`. Missing
context/cost data shows `?`; cost is Claude's estimate, not an invoice. It
performs only bounded Git ref reads, without scanning the worktree or
contacting the network. See the
[status-line reference](https://code.claude.com/docs/en/statusline).

Usage reserves do not need it: a `claude-as` launch with a reserve makes the
reserve guard its status line, which records the account's usage itself,
without Node, and then runs the status line command your settings name (this
helper, if they name it) for the footer
([usage reserves](account-launchers.md#what-the-guard-checks)).

### Session tokens

The `used` segment counts as Codex's `used-tokens` does: input not read from
the prompt cache (`input_tokens` plus `cache_creation_input_tokens`) and
output, summed over every response in the session's transcript
(`transcript_path`) and its subagents' transcripts under
`SESSION/subagents/`, workflow agents included; cache reads never count. A
fork's transcript can begin with a copy of the response that started it,
which counts once.

Claude Code reports no such total, and reading a long session's transcripts
in full can take over a second, so the helper keeps how far it has read each
transcript, and the sums so far, in one private cache file per session under
`${XDG_CACHE_HOME:-~/.cache}/coding-agent-kit/statusline/` (folder 0700,
files 0600, holding the transcript path, the subagent transcript names, read
offsets, a fingerprint of each transcript's first 64 bytes, the last message
id and the counts, never what was said). Each run reads only what was
appended since, at most 16 MiB, so a long session seen for the first time
catches up over a few refreshes and shows `13.7M+ used` meanwhile; `+` also
marks a total that leaves out a transcript it cannot read now, or subagent
transcripts past the first 1000. A transcript that is shorter, replaced, or
starts otherwise than when it was read is counted again from the start. A
cache unchanged for 30 days is removed when another session starts one.

The transcript format is Claude Code's internal one: the segment is omitted
when the transcript or the cache folder cannot be used, and responses the
transcripts do not record are not counted, so the count can trail the cost
estimate.

## Notifications

`permission_prompt` and `idle_prompt` events emit
[Claude's `terminalSequence`](https://code.claude.com/docs/en/hooks#emit-terminal-notifications),
using OSC 99 for Kitty, OSC 777 for Ghostty/Warp/rxvt, or OSC 9 for
iTerm2/WezTerm/Windows Terminal. The terminal handles desktop delivery,
including remote sessions when terminal identification is available. Enable
notifications for the terminal in OS settings; unsupported terminals and
non-interactive sessions may ignore them. The notice contains only the
project name and a fixed status, never prompt or command contents. Other
events and notification types produce nothing.

## Git hook checks

A local `PreToolUse` helper does the common bypass checks of
`block-no-verify@1.1.2` in process, without npm startup or downloads: it
blocks the usual `--no-verify`, commit `-n`, and `-c core.hooksPath=...`
forms. A `-n` counts only among the arguments of `git commit` itself, so the
one of `git commit -m x | tail -n 20` passes. This is a conservative text
check, not a shell parser; quoted text can trigger it, and indirect bypasses
are outside its scope. Successful checks do not grant permission or skip the
classifier.

## Wiring the helpers

A [checkout install](install.md#from-a-checkout) prints the helper commands
with the checkout's absolute path. In Claude Code's `settings.json`, the
helpers go in as:

```json
{
  "statusLine": {
    "type": "command",
    "command": "node \"/home/u/src/coding-agent-kit/helpers/statusline.cjs\""
  },
  "hooks": {
    "Notification": [
      {
        "matcher": "permission_prompt|idle_prompt",
        "hooks": [{ "type": "command", "command": "node \"/home/u/src/coding-agent-kit/helpers/notify.cjs\"" }]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [{ "type": "command", "command": "node \"/home/u/src/coding-agent-kit/helpers/check-git-hooks.cjs\"" }]
      }
    ]
  }
}
```

A `settings.json` shared by machines whose home directories differ can name
the helpers relative to the home directory instead: a
[managed install](install.md#managed-install) puts them in
`~/.claude/coding-agent-kit/` (or copy or link `helpers/*.cjs` there
yourself), and each command takes this form, with `notify.cjs` and
`check-git-hooks.cjs` for the two hooks; a managed install prints these
commands when it places a link:

```
node -e "require(require('os').homedir() + '/.claude/coding-agent-kit/statusline.cjs').main()"
```

Each helper exports `main`, which does what running the file does.

## Codex session cleanup

Codex keeps every session until someone deletes it, while Claude Code
deletes the transcripts that have been inactive for `cleanupPeriodDays`.
`prune-codex-sessions.cjs` applies the same rule to Codex: it deletes each
session whose rollouts under `<codex_home>/sessions/` and
`<codex_home>/archived_sessions/` have not changed for a number of days (90
by default), oldest first, by running `codex delete --force ID`, so Codex
removes its own records of the session (the thread list and the paginated
history in its SQLite home) together with the files. A deleted session can
no longer be resumed.

It runs as an async Codex `SessionStart` hook: Codex starts it in the
background and does not wait for it. A hook run starts a pass only when no
pass started in the last 24 hours (the `last-run` file in
`${XDG_STATE_HOME:-~/.local/state}/coding-agent-kit/prune-codex-sessions/`),
spends at most 5 minutes on it, leaves the rest for the next pass, and
writes what it did to `last-run.log` beside `last-run`, never to stdout.
Codex stops the hook when the session that started it ends, so a pass ends
there too, and a session of a few seconds may not start one.

- `<codex_home>` is `CODEX_HOME`, else `~/.codex`, and `codex delete` runs
  with the hook's environment.
- A pass that starts in a codex-as account home (`accounts/NAME` with its
  `codex-as.initialized`) works in the shared codex home that the account's
  `session_index.jsonl`, `sessions` and `archived_sessions` links lead to:
  it reads the rollouts there and runs `codex delete` with `CODEX_HOME` set
  to that home and the rest of the hook's environment, `CODEX_SQLITE_HOME`
  included. Codex rewrites `session_index.jsonl` by renaming a new file over
  it, which in the account home would replace the link with a file of the
  account's own. When one of the three is not the link codex-as made, or
  the home they lead to does not hold this account under `accounts/`, the
  pass deletes nothing and its log says why. codex-as itself restores an
  index link that Codex replaced with a copy (see
  [account launchers](account-launchers.md)) and refuses any other link
  that is not its own.
- The shared home's `auth.json` is the root login of native Codex and its
  desktop and IDE clients, which codex-as never reads or changes, and
  deleting a session needs no login. So a pass from a codex-as account home
  runs `codex -c 'cli_auth_credentials_store="ephemeral"' delete --force ID`:
  each delete keeps its credentials in memory only, and loads, refreshes and
  writes no `auth.json`. A Codex that refuses that setting fails each
  delete of such a pass, and the log names it.
- Codex serializes its writes to `session_index.jsonl` with
  `$CODEX_HOME/session_index.jsonl.lock`, and each codex-as account home
  holds a lock file of its own there, not a link to the shared one. A pass
  rewrites the shared index under the shared home's lock only, so it does
  not exclude a codex-as session that writes the index through its
  account's link: a thread name that such a session sets between one
  delete's read of the index and its rename (a few milliseconds per
  delete) loses its line in the index. The thread and the name that the
  SQLite home holds for it stay.
- A pass stops when `codex` is not on the hook's `PATH`; a session that
  `codex delete` refuses stays, and the log names it.
- It judges a session by the newest modification time of its rollouts alone
  (Codex starts another one when the session's history is reverted), and
  again just before it deletes the session. So a pinned thread is deleted
  like any other, one that is open but unused can be, and Codex deletes the
  session's subagents with it, recent ones too.
- Disk space that SQLite frees stays inside its files for reuse; they do
  not shrink.
- On Windows it does nothing.

Wire it in `<codex_home>/hooks.json`, with the retention in days passed to
`main`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "node -e \"require(require('os').homedir() + '/.claude/coding-agent-kit/prune-codex-sessions.cjs').main({ days: 90 })\"",
            "async": true,
            "timeout": 600
          }
        ]
      }
    ]
  }
}
```

Codex runs a hook only once it is trusted: the next session shows "Hooks
need review", and "Trust all" records the hook's hash under `[hooks.state]`
in `config.toml`, so a changed command needs another review.

## Colour: launchers and status line

The launchers style only their own messages: headings cyan, questions and
warnings yellow, saves green, errors red. Native Codex and Claude output,
completion lists and the output of `--list`, `--labels` and `--show-config`
are never styled. `--info` styles only its own words, under the same policy
for its standard output: the heading cyan, missing data yellow, and each
window's use in the status line's colours (green, yellow from 70%, red from
90%). Stored emails, plans and labels stay plain. Under `auto` piped output
stays plain too, so a preview that pipes `--info`, such as an fzf-tab one,
sets `CODING_AGENT_KIT_COLOR=always` for it.

- `CODING_AGENT_KIT_COLOR=auto` (also when unset or invalid) styles a message
  only when its destination is a terminal, so redirected logs stay plain;
  `always` and `never` force it.
- A non-empty `NO_COLOR` or `TERM=dumb` turns colour off, even with `always`.

The status line follows the same colour policy: model cyan, effort magenta,
location blue, and estimated cost yellow. Context usage and the 5-hour and
weekly limits are green below 70% used, yellow at 70% used or above, and red at
90% used or above, using the reported percentage before rounding, so a limit
segment turns yellow at 30% left or below and red at 10% left or below. Unknown
context usage and the session tokens stay uncoloured.
Claude captures status-line stdout, so `auto` stays plain there. Set
`CODING_AGENT_KIT_COLOR=always` in the status-line command to enable colours in
Claude; `NO_COLOR` and `TERM=dumb` still take precedence. Direct `formatStatus`
calls remain plain unless styling is explicitly requested.
