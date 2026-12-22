# Changelog

## 0.16.0

- Interactive `codex-as` launches can offer a stable Codex update before
  starting the requested session. Choose to run the native updater in the
  shared home, skip once or skip that release across accounts. Enter skips.
  Set `check_for_update_on_startup = false` in the shared Codex configuration
  to opt out. See [Codex updates](docs/codex-as.md#codex-updates).
- Manual file-by-file installs should include `lib/codex-as/updates.py`.
  The managed install includes it automatically. Claude Code still manages
  its own updates.

### Sessions and logins

- The Codex session cleanup hook judges a session by its newest rollout and
  looks again right before each delete. It could delete a session in use
  whose first rollout was past the retention, once its history had been
  reverted.
- `codex-as NAME resume --last` and the resume picker take over only the
  sessions that Codex 0.168.0 and newer list: those of the launch directory,
  of every model provider, and none that another ChatGPT login created. They
  closed idle Desktop sessions of other logins and of linked Git worktrees.
  With Codex 0.161.0 to 0.164.0, a session of a linked worktree that the
  root daemon holds now needs `resume UUID`. Takeover no longer uses Git.
- A takeover asks first when a spawned agent that is archived on its own is
  running, and no longer fails when another launch releases the same session
  at that moment.
- After a logout inside Codex, moving the secrets file aside and running
  `codex-as NAME` logs in and starts Codex. It saved the new login and then
  refused the launch.
- A new login under an existing name starts without the usage recorded for
  the earlier one, in both launchers.
- `claude-as` captures the token of a new login with Claude Code 2.1.296 and
  every newer release. It did so with 2.1.296 alone, and any other version had
  to show the token for a manual paste. A refused or incomplete code is
  reported each time.
- `codex-as` accepts a login file in which a browser login stored an API key
  beside its ChatGPT tokens.
- On a volume that ignores case, as macOS's by default, both launchers refuse
  a name that differs from a saved account only in case. They opened that
  account without its usage reserve.

### Launching

- `claude-as` runs Claude Code under the caller's umask. Every file that a
  session created was private (umask 077).
- Native Codex keeps the caller's open descriptors, so
  `--output-schema <(...)` works through `codex-as`, and `nohup codex-as`
  survives a hangup.
- `codex-as NAME sandbox -p PROFILE` applies the shared profile file. The
  command could run without the profile's restrictions, with no message.
- A project settings file above or in the launch directory that you may not
  read, as in another user's private `.claude` or `.codex`, no longer stops
  either launcher.
- Both launchers accept private directories with a set-group-ID bit, which
  Linux passes on from a parent directory.
- A session deletion no longer locks an account out when the shared session
  index holds a line that Codex cannot read.
- A refused launch names the settings file at fault or gives the system's
  reason, such as a full disk, and says when an account does not exist.
  Python 3.6 to 3.10 get the one-line version requirement.
- `codex-as` refuses `--cloud` with its own message, because Codex does not
  take it with the shared SQLite home.

### Usage reserves

- A guarded `codex-as` TUI turns off the switch to Codex Cloud (codex-cli
  0.165.0 or newer), because the reserve guard's hooks do not run there.
- The relaunch command that a refusal prints names both reserve flags, so the
  other window keeps the reserve that the refused session had.
- A guarded session that stays open for more than 30 days keeps its guard
  state while it runs.
- A guarded `codex-as` starts Codex also when its stderr is closed or on a
  full disk. It no longer warns that a reserve was not enforced after a
  completed `/compact` or a code-mode script that calls no tool.
- `--info` keeps the usable window when the other one is unusable. `--labels`
  and the completion list every account when the metadata of one is damaged.

### Scheduled windows

- `codex-as --windows --enable` first starts Codex with the PATH of the
  scheduled units and refuses when that fails. It accepts a group-writable
  `~/.config` when the group is your user private group, says why it refuses
  a directory, and leaves no empty unit file on a full disk.
- Accounts whose windows are due together no longer fail each other's start
  as busy. The journal shows why a start failed.
- Windows are planned again when the last reply spans a window's reset.
- Window requests run in the kit's private state directory instead of the
  shared temporary directory, where another user could add instructions.

### Managed install

- An install or update no longer uses the Git repository around the directory
  it starts in, or the one that a Git hook exports in `GIT_DIR`. It could
  fail there or write the kit's tags into that repository.
- On the `main` channel, an update after a broken-off download fetches again
  instead of failing with `cannot export`.
- Ctrl-C at a terminal ends an install or update at once, and an ssh command
  of your own can ask for a passphrase there.
- The managed install works with `safe.bareRepository=explicit`, the default
  of Git 3.0. An older installed release cannot update itself under that
  setting. Run the bootstrap with `--reinstall` once.
- A downloaded `install.sh` without a checkout next to it runs as the managed
  bootstrap, as documented.

### Helpers and completion

- The Git hook guard looks for the short skip flag among a commit's own
  arguments only, so the options of a later command in the same line no
  longer refuse it.
- The status line counts the response that starts a fork once.
- Bash completion after `codex-as NAME` and `claude-as NAME` completes file
  names as the native commands do (Bash 4 or newer), works at a cursor before
  a typed word, and loads an installed Codex completion on first use.

## 0.15.0

### Breaking changes

- Use a single Codex window interface. `codex-as --windows [NAME]`
  previews offline, `codex-as --windows --now [NAME]` checks due windows
  once, and `codex-as --windows --json` returns the version 1 plan.
  These replace `--start-window NAME [--dry-run]`, `--windows --dry-run`
  and `--window-plan`. A manual check no longer waits for a nearby reset.
  The existing 15-second margin, reserve checks, per-login attempt
  records and systemd delivery remain in effect.
- Both launchers drop `--list-accounts`, `--account-info` and
  `--account-labels`. Use `--list`, `--info NAME` and `--labels`.
  Use `claude-as --label` in place of `--set-label`. Short options stay.
  Restart shells that have cached old completions. The standalone
  `check.py accounts` completion entry point is removed.

## 0.14.0

- `codex-as --windows` previews configured accounts together. Use `--plan`
  for the earliest target or `--now` to check all due accounts once.
  Each eligible account can spend quota. The single-account command,
  offline JSON plan and per-window defaults are unchanged.
- On Linux, `codex-as --windows --enable` opts this user into an
  [event-driven schedule](docs/codex-as.md#scheduled-window-starts).
  Check it with `--status` and stop it with `--disable`. Installation,
  updates and configuration alone never enable delivery.
- Corrected reset times and recovered readings survive the usage cache's
  write limit. A short per-account lock serializes concurrent updates.
  Each saved change to a reset can now notify an interested consumer,
  including a small change saved with a new usage percentage.
- Manual file-by-file installs need `lib/codex-as/batch.py` and
  `lib/codex-as/schedule.py` for these commands.

## 0.13.0

- `codex-as --window-plan` prints the next useful check for each opted-in
  account in one offline JSON query. It includes known reserve release
  times. The query consumes no quota.
- An external scheduler can opt into [window change notifications](docs/codex-as.md#window-plan-and-change-notifications).
  The kit signals meaningful changes after saving a guarded reading.
  It installs no schedule, starts no watcher and makes no background
  request. Existing launch options and defaults are unchanged.

## 0.12.0

- `codex-as --start-window NAME` can send a small, quota-consuming request
  after an observed reset. Opt in by account and window in
  [configuration](docs/configuration.md#codex-window-starts). Weekly and
  five-hour starts both default to off. `--dry-run` previews the decision
  offline. The kit installs no scheduler.
- The command uses the existing reserve guard, coalesces due windows and
  records each attempt per login before requesting a reply. It checks the
  reply and the saved reset times. An uncertain outcome leaves the attempt
  recorded to avoid duplicate requests. See the
  [setup guide](docs/account-launchers.md#starting-a-codex-usage-window).
- Bash and zsh complete the new option, account name and `--dry-run`.
  Manual copies of individual files need the new `lib/codex-as/window.py`
  module for this command. Existing command syntax and defaults are unchanged.

## 0.11.0

- Managed installs accept `--channel main` to follow the latest commit on
  the main branch, including changes without a release tag. Use the
  bootstrap from main to switch an existing install. Both launchers show
  the full commit ID and channel in `--version`. Numeric channels and the
  default for new installs still follow releases.

## 0.10.1

- `prune-codex-sessions.cjs` keeps the links of the codex-as account it
  runs in. Codex rewrites `$CODEX_HOME/session_index.jsonl` by renaming a
  new file over it, and 0.10.0 ran `codex delete` with the hook's
  `CODEX_HOME`, so a pass that started in a codex-as session replaced the
  account's link to the shared index with a filtered copy of its own: the
  shared index kept the deleted sessions, and codex-as then refused the
  account with `managed link .../session_index.jsonl is missing/replaced`.
  A pass that starts in a codex-as account home now reads the rollouts of
  the shared codex home that the account's `session_index.jsonl`,
  `sessions` and `archived_sessions` links lead to, and runs
  `codex delete` with `CODEX_HOME` set to that home and the rest of the
  hook's environment; when one of those is not the link codex-as made, it
  deletes nothing and logs why. Each such delete also gets
  `-c 'cli_auth_credentials_store="ephemeral"'`, so it never loads,
  refreshes or writes the shared home's `auth.json`, the root login that
  codex-as never touches; a delete needs no login. Any other Codex home
  is pruned as in 0.10.0, and the hook command is unchanged, so Codex
  keeps trusting it.
  Such a pass rewrites the shared index under the shared home's lock,
  which codex-as sessions do not take, so a thread name that one of them
  sets during a delete can lose its line in the index (docs/helpers.md).
- The pre-commit hook `claude-customizations` also runs
  `tests/prune-codex-sessions.cjs`, whose version probe of the installed
  Codex runs in a temporary home instead of the real `~/.codex`.
- codex-as restores the account's `session_index.jsonl` link when Codex
  replaced it. Codex deletes a session (`codex delete`, `/delete` in the
  TUI, `thread/delete`) by renaming a filtered copy of the index over
  `$CODEX_HOME/session_index.jsonl`, so a session deleted in a codex-as
  account left a copy of the account's own where the link was, and every
  later launch of the account was refused. The account's last exiting
  client, or the next launch while no client of it runs, now merges that
  copy back under Codex's index locks of both homes: the copy's lines that
  the shared index lacks join it, the lines of the sessions deleted (no
  longer in the copy, and with no rollout left) leave it, and the link is
  restored with a warning. This also repairs an account that a 0.10.0
  prune pass broke, on its next launch. A file there that holds anything
  but index lines is still refused unchanged, and so is a launch while
  another client of the account runs. The rewrite holds the shared home's
  lock, which other accounts' sessions do not take, so a thread name that
  one of them sets meanwhile can lose its line in the index
  (docs/account-launchers.md).
- The usage-reserve guard finds the session of
  `codex-as NAME exec resume --last --all` again. With `--all` it may
  continue a session of another directory, and codex-cli 0.173.0 and
  0.174.0 record that session's directory in the new turn, where 0.169.0
  recorded the run's, so the check after the run lost the run's own
  session; a turn begun in any directory now counts with `--all`.

## 0.10.0

- New helper `helpers/prune-codex-sessions.cjs`, an async Codex
  `SessionStart` hook that deletes old Codex sessions, as Claude Code's
  `cleanupPeriodDays` does for its transcripts. At most once a day it runs
  `codex delete --force` for each session whose rollout under
  `<codex_home>/sessions/` or `archived_sessions/` has not changed for the
  days passed to `main` (90 by default), oldest first and for at most 5
  minutes a pass, and logs the pass to `last-run.log` in
  `${XDG_STATE_HOME:-~/.local/state}/coding-agent-kit/prune-codex-sessions/`.
  `docs/helpers.md` shows the `hooks.json` entry.
- The managed install also links
  `~/.claude/coding-agent-kit/prune-codex-sessions.cjs`, and the installer
  prints the hook command after the Claude Code helpers. A new linked path is
  a contract change, hence the new minor line; nothing else changes.

## 0.9.2

- With a usage reserve, `codex-as` and its guard tell a session's rate limits
  by turn, not by time. Each hook event of native Codex names its turn, and
  Codex writes that turn's id into the rollout; the guard notes the turns that
  its launch's hooks were called for, and only a snapshot in one of them is
  the launch's own. What another client wrote in the same thread, before or
  after, never counts for the guard's decision, except where the rollout's
  lines cannot be told by turn (`docs/codex-as.md` lists the cases): there
  the guard reads the lines since the launch started, as 0.9.1 does. A
  launch that resumes a session within 5 seconds of another client's last
  snapshot there is no longer judged on that snapshot, and one that resumes
  it within 5 seconds of a client that was killed in mid turn is no longer
  refused with `no usage data since this session started`.
- After a run with a usage reserve, `codex-as` reads the last 1 MiB of each
  rollout that the guard's hooks were called in. When that part of one of
  them names a turn, the account's usage that `--info` shows comes from the
  turns those hooks named only, whoever created the thread, so in that part a
  turn of another client in the same thread never counts: a thread that this
  account created and another account continues no longer feeds this
  account, and a thread of another creator that the run continued without
  naming it (`resume --last`, the picker, `/resume`) now does. When those
  turns hold no snapshot there, the stored usage stays. The recorded time is
  then the reply's, not that of the later line that carries its rate limits.
- Without a snapshot of its own (a session's first prompt, a sub-agent's
  first tool call), the Codex guard reads the account's attested usage,
  `codex-usage-NAME.json` in
  `${XDG_STATE_HOME:-~/.local/state}/coding-agent-kit/guard/`, and no longer
  the record that `--info` shows, which launches without a reserve write too.
  Only launches of this release with a usage reserve write the attested
  usage, from their own turns: their guard at its hook events, and `codex-as`
  when Codex exits. The newest reading wins.
- Right after the update nothing is attested, so such an event has nothing
  to be checked against and goes through, until a launch of this release with
  a usage reserve has read a reply of the account. From its first reply on, a
  session is judged on its own snapshots as before. A wrong record that an
  earlier release wrote no longer refuses anything; `--info` shows it until a
  run of the account records a newer snapshot.
- An attested reading that is no longer true (a window that the provider
  reset before its reset time) refuses events without a snapshot of their
  own, such as the first prompt of each new session with a reserve, until one
  of these ends it: a newer reply read by a session of the account with a
  reserve, which a launch gets when the stored reading passes its reserves (a
  lower reserve, or that window's reserve off and another one on); the stored
  reset time; or removing `codex-usage-NAME.json`, which is always safe,
  since the next such reply writes it again. A session of the account that
  still holds the old reading in its own turns writes it back at its next
  prompt or tool call, so such sessions are closed, or relaunched with that
  window's reserve off, before the file is removed. The relaunch that a
  refusal names, with the refused window's reserve off, gets past the
  refusal for that launch. When that leaves no reserve on, the relaunch runs
  without hooks and leaves the attested reading as it is: its exit still
  records the account's usage that `--info` shows, which later sessions with
  a reserve are no longer judged on.
- Sessions that 0.9.0 or 0.9.1 started run the new guard from their next hook
  event on, under the trust given before: the hook definitions are
  unchanged. They keep reading their rollout by time until they exit, read
  the attested usage too, and attest nothing; their launchers record the
  account's usage at exit as before.
- Launches without a usage reserve are as in 0.9.1: they pass no hooks, open
  nothing in `guard/` and record the account's usage as before, with its
  known gaps: a session switched inside Codex (`/resume`) is missed, and
  another account that resumes, during the run, a thread this account
  created can be counted. A launch with a reserve whose hooks ran but whose
  rollouts name no turn in their last 1 MiB (hook events without a turn id,
  rollouts without turn ids in UUID form) records its usage the same way, so
  a sub-agent's rollout that another account created in a session resumed by
  id no longer counts. A launch with a usage reserve in which Codex ran none
  of the guard's hooks, such as a session without a prompt, leaves the stored
  usage as it is, where 0.9.1 recorded what it found by creator and time,
  which could be another account's turn in a session this account created.

## 0.9.1

- After a run, `codex-as` no longer records a rate-limit snapshot from before
  that run as the account's usage. 0.9.0 opened the rollouts written up to 300
  seconds before the run started, for a file server whose clock lags this
  host's, and counted the lines of those 300 seconds too. A session resumed by
  id is read whoever created it, with a usage reserve its sub-agents' rollouts
  as well, so the last snapshot that another account had left there became
  this account's record: `--info` showed that account's windows, and the
  reserve guard, which reads the record until the session has a snapshot of
  its own, decided on them, refusing prompts and tool calls at a reserve this
  account had not reached. The allowance for the file server's clock now
  widens only which rollouts are opened. A snapshot counts when its own line
  is stamped from the moment `codex-as` starts Codex on, to the millisecond,
  without the 5 seconds before the launch that earlier releases allowed.
- The update does not repair a record that 0.9.0 wrote this way: it stays
  until a run of the account records a newer snapshot of its own, and the
  guard counts it until the recorded window resets. Where the guard refuses a
  session's first prompt on it, the relaunch that the message names, with that
  window's reserve off, gets past it.
- The guard's own reading of a session is unchanged: it counts the lines
  stamped from 5 seconds before the launch started. A launch that resumes a
  session within 5 seconds of another account's last snapshot there is judged
  on that snapshot until a reply brings one of its own. The snapshot never
  becomes this account's record, so a relaunch is not judged on it.

## 0.9.0

Usage reserves become a guard on the natives' own hooks, which works with
every account's own login and the natives' own folders, in place of the 0.8
enforcement and the Claude login it needed, which leave the kit. A minor
release that breaks the public contract: it removes an own option, a
configuration table and public paths, and adds public paths. A launch with
both reserves off, as by default, starts the native with the same arguments
and environment as before. A managed install takes it as a channel switch:
`"${XDG_DATA_HOME:-$HOME/.local/share}/coding-agent-kit/current/install.sh" --update --channel 0.9`.

Breaking changes:

- Protected mode is removed. A launch with a reserve on starts no request
  gate, monitor or OS boundary, and protected mode's refusals
  (`codex-as: usage reserve protection refused: REASON. ...` and
  `claude-as: protected mode refused: REASON.`), its pause and passing-check
  lines and its F12 continuation are gone with it. The reserve flags and the
  `[usage_reserve]` tables keep their syntax, values and resolution. A 0.8
  kit that reads the same file still runs a launch with a reserve on in
  protected mode, which refuses among others every setup-token Claude
  account, so a shared file that turns a reserve on needs 0.9.0 or newer on
  every host.
- Native login is removed. `claude-as --enroll-native NAME` is no own option:
  it gets the hint of any other dash word before NAME
  (`claude-as: --enroll-native is not a claude-as option; ...`, exit 1). A
  `[claude_auth]` table warns `unknown key claude_auth ignored`, and every
  Claude account launches with its setup-token `<secrets_dir>/claude-NAME`;
  a name that only had a native-login enrollment has none, so `claude-as NAME`
  offers to enroll one. The kit no longer reads, lists or completes the
  native-login layout `<secrets_dir>/native-claude-accounts`, and leaves it in
  place: sign out with
  `CLAUDE_CONFIG_DIR=<secrets_dir>/native-claude-accounts/NAME/config claude auth logout`,
  then remove the directory.
- Thirteen public paths are removed, which a copied install drops too:
  `lib/coding-agent-kit/gate.py`, `monitor.py`, `supervise.py`,
  `sandbox_linux.py` and `sandbox_macos.py`; `lib/codex-as/protect.py`,
  `gate.py` and `reader.py`; and `lib/claude-as/native.py`, `policy.py`,
  `bearer.py`, `provider.py` and `protect.py`. No other path moved.
- Two new public paths, which a copied install must include:
  `lib/coding-agent-kit/guard.py` and `guard_launch.py`. Both launchers load
  `guard_launch.py` on every launch (`codex-as` also for its metadata
  queries), so a copy without it prints `incomplete install at ROOT`; a
  guarded launch (a reserve on and a form that starts model work) also needs
  `guard.py` and refuses the same way without it. Linked and managed
  installs and checkouts are unaffected.

Removed:

- Protected mode: the per-invocation request gate and monitor, the
  launcher-side supervisor, the OS boundaries (Landlock and seccomp on Linux,
  the Seatbelt profile and its self-test on macOS), protected `codex-as` and
  protected `claude-as`, with their host and release minimums (codex-cli
  0.167.2, Claude Code 2.1.322, macOS 27.2), refusals, pause line and
  continuation prompts.
- `claude-as --enroll-native NAME`, its Bash and zsh completion and its help
  line; `[claude_auth]` and its `mode` values `"setup-token"` and
  `"native-login"`; the native-login layout
  `<secrets_dir>/native-claude-accounts/NAME/{config,account.json}`.
- The quota evaluator, its observation and verdict types, quota families and
  tunables in `lib/coding-agent-kit/reserve.py`, which keeps the reserve
  flags, the policy resolution and the number and time formatting, and holds
  the guard's decision and messages.
- The test suites `tests/sandbox.sh`, `gate.sh`, `supervise.sh`,
  `codex-reserve.sh` and `claude-reserve.sh`, their fixtures and their
  pre-commit hooks.
- AGENTS.md's scoped exceptions to the dependency rules for protected mode.

Added:

- The reserve guard, which a guarded launch uses:
  `lib/coding-agent-kit/guard.py`, the hook command that the launcher
  injects for that one launch, one short process per hook event under the
  launcher's own Python, and `lib/coding-agent-kit/guard_launch.py`, what
  both launchers need to start such a launch. The launchers write nothing
  to the configuration under `~/.claude` or `~/.codex`. While the account's
  own usage data shows an enabled window at or below its reserve, the guard
  refuses new prompts, which are not sent, and tool calls, which are denied
  with the reason, and it allows again by itself once that window has reset.
  A reading counts until its window resets, however old it is, and a Codex
  reading above 100 percent counts as 100; in Claude Code the guard's status
  line records only windows from 0 through 100 percent, like the status line
  helper, so a window above 100 percent there is no reading, and a session
  whose status line reports only such windows has no usage data (below). A
  window without a current reading has nothing to check.
- `claude-as` passes the guard in one `--settings` argument before the
  caller's arguments: `SessionStart`, `UserPromptSubmit`, `PreToolUse` for
  every tool and `Stop` hooks, and the guard as the launch's status line.
  Claude Code hands its rate limits only to the status line, so the guard
  records them there in the account's usage file `claude-NAME.usage.json`,
  which `--info` reads, then runs the status line command of the user's
  settings with the same input and prints its output: it needs no Node and
  no wiring outside the kit. A denied tool call ends the turn, and a turn
  that ends at a reserve stays ended, also beside a `Stop` hook of the
  user's that would continue it. Claude Code also blocks a prompt or a tool
  call whose hook cannot run (`"onFailure": "block"`).
- `codex-as` passes the guard as `-c hooks.UserPromptSubmit=...` and
  `-c hooks.PreToolUse=...` after its own `-c` values, with the same
  definitions on every launch, account, host and kit release: Codex asks
  once in "Hooks need review" to trust them and keeps that trust in the
  shared `config.toml`. The guard reads the newest rate-limit snapshot in
  the session's rollout since the launch started, whatever its limit family,
  else the usage in the account record from earlier runs, each window told
  by its length (300 or 10080 minutes), never by its slot. A guarded launch
  turns goals off (`-c features.goals=false --disable goals`), since a goal
  continues on its own after a denied tool call; a launch with both reserves
  off keeps them.
- A session without usage data is blocked, never before its first reply: a
  Claude Code session whose status line has recorded no usable window (from
  0 through 100 percent, with a reset time) 120 seconds after the first sign
  of a reply (a tool call or the end of a turn), as on an account that
  reports no window, with a status line input whose only windows are above
  100 percent, under a `statusLine` of the server-managed settings or, on
  WSL, of a Windows registry policy, which Claude Code runs in place of the
  guard's, or when the status line cannot write to the kit's state
  directory (a full disk, a home directory at its quota); a Codex session
  whose rollout since the launch started has a usage line, or at a prompt a
  model response, but no rate limits. An account whose server reports no
  window needs its reserves set to `"off"`.
- A guard that fails on a prompt or a tool call (an event it cannot read, a
  launch format it does not know, any error) blocks it with a message that
  names the error and the way out; on its other events a failing guard
  stays silent.
- Block messages give each window at its reserve with its remaining share,
  its reserve and the time to its reset, or the cause of the missing data
  (`the status line has recorded no rate limits: this account reports
  none, a server-managed or registry policy replaced the status line, or a
  write to coding-agent-kit's state directory failed` for `claude-as`, `the
  session's rollout shows no rate limits` for `codex-as`), then what was
  stopped and the relaunch, for example
  `claude-as --reserve-weekly off NAME --continue` or
  `codex-as --reserve-5h off NAME resume --last`.
- Hooks that the native does not run are reported where the kit can tell.
  In Claude Code the guard's status line prints `reserve guard not running`
  as the first footer line when its input has a usable window (the session
  has had a reply) and no hook has run, and the next guarded launch of the
  account warns `claude-as: NAME: an earlier launch ran without its usage
  reserve guard: Claude Code did not run the injected hooks.` After a Codex
  run, `codex-as` warns when the run's own sessions show that Codex did not
  run the guard's hooks, and gives a notice when the session that shows it
  may be another client's of the account; it also prints the guard's latest
  block message after a headless run, since `codex exec` exits 0 either way
  and shows no reason for a refused prompt.
- A guarded `claude-as` launch warns on standard error before Claude Code
  starts, and launches anyway, when Claude Code's cached server-managed
  settings, `remote-settings.json` in its configuration directory, set
  `disableAllHooks`, `allowManagedHooksOnly`,
  `strictPluginOnlyCustomization` (true, or a list naming hooks) or a
  `statusLine` that Claude Code accepts. The warning names the keys and
  their effect and says that the copy may be another account's, since
  every `claude-as` account shares that directory; the copy refuses no
  launch for these keys, and a launch without a reserve gives no warning.
- Headless Codex runs with a reserve (`exec` in every form, `review`) are
  refused until the guard's tool hook has run under Codex on this host,
  since a headless run skips a hook that is not trusted without a word; a
  marker in the guard directory records it, and goes when a run's own
  sessions show that the hooks did not run.
- A guarded `claude-as` launch keeps its session in its own process: it sets
  `CLAUDE_DISABLE_ADOPT=1` and `CLAUDE_CODE_DISABLE_AGENT_VIEW=1`, since a
  session in Claude Code's background process would run with the environment
  and credential of whichever launch started that process, and removes
  `CLAUDE_CODE_RESUME_INTERRUPTED_TURN`, which would re-run a turn that the
  guard stopped.
- Minimum versions for a guarded launch: Claude Code 2.1.296 or newer,
  refused when older or when `claude --version` names no version; codex-cli
  0.161.0 or newer, the minimum of every `codex-as` launch, with no other one
  for reserves. Minimums only, with no upper bound.
- The guard directory `${XDG_STATE_HOME:-~/.local/state}/coding-agent-kit/guard/`,
  owned and 0700: the state files of each guarded launch, which a guarded
  launch removes 30 days after that launch started (`codex-as` also when its
  own run ends), and the Codex marker. A managed install's guard is
  reached through its `current` link, so a session keeps a guard across kit
  updates.
- `CODING_AGENT_KIT_GUARD`, `CODING_AGENT_KIT_GUARD_SCRIPT` and
  `CODING_AGENT_KIT_GUARD_PYTHON`, the launcher's channel to its guard:
  every launch removes them from the environment and only a guarded one sets
  them. They are no interface for other programs.

Changed:

- The reserve flags and the `[usage_reserve]` tables turn the guard on for a
  launch, which runs the native as usual, on every account and with the
  natives' own folders; their syntax, values and resolution are unchanged.
- With a reserve on, both launchers refuse a form the guard's hooks cannot
  cover before the native starts, with exit 1 and one line that ends
  `; to launch without usage reserves, run TOOL --reserve-5h off --reserve-weekly off NAME with the same arguments.`
  Among them:
  - `claude-as`: `-p`, `--print` and `--init-only`; a standard output that
    is not a terminal; `--bg` and `--background`; the commands `agents`,
    `attach`, `respawn`, `ultrareview`, `auto-mode critique`, `plugin eval`,
    `mcp serve` and `gateway`; `remote`, `sync`, `bridge` and `daemon` as the
    first argument; a `--settings` of the caller's; `--safe-mode` or `--bare`
    before `--` as a separate word that is an option's value, as in
    `--model --bare` (spelled `--model=--bare` it is no switch and launches;
    as options, both are refused on every launch, with a reserve or
    without); `CLAUDE_CODE_SAFE_MODE` or `CLAUDE_CODE_SIMPLE` set to anything
    but off, or a non-empty `CLAUDE_CODE_SHELL_PREFIX`, in the environment or
    a settings `env`; `disableAllHooks` in a user, project, local or managed
    settings file, and `allowManagedHooksOnly`,
    `strictPluginOnlyCustomization` or a `statusLine` in the machine's
    managed settings; a settings `env` that reopens what a guarded launch
    closes; a Claude Code older than 2.1.296.
  - `codex-as`: `cloud`, `app-server` (but for its schema generators),
    `exec-server`, `remote-control` and `debug app-server`;
    `git-credential` unless its first word is an operation (`get`,
    `store`, `erase`, `capability`) or `help`, since a Codex before
    0.169.0 takes it as a prompt; a `-c` or `--config` value under `hooks`;
    `--disable hooks`, a `-c` value that turns the hooks feature off, or the
    hooks feature turned off under `[features]` of a configuration file Codex
    loads for the launch (shared, profile, project, system or managed); a
    guard hook turned off under `[hooks.state]`; `--enable goals`, a `-c`
    value that could turn goals on, or goals set to anything but false in a
    managed layer; `--ephemeral`; `--ignore-user-config`; `--worktree`; a
    login that names no ChatGPT user and workspace, as an API key login
    does; a headless run before the tool hook has run on this host.
- With a reserve on, the forms that start no model work launch as without
  one: for `claude-as` a help or version option with no operand and the
  commands that start no session (`doctor`, `update`, `mcp list` and
  others), and for `codex-as` help and version, `app-server`'s schema
  generators (`generate-ts`, `generate-json-schema`,
  `generate-internal-json-schema`), `git-credential` with an operation or
  `help`, and every subcommand that is neither guarded nor refused.
- A guarded launch prints `TOOL: usage reserves for NAME: ...; hooks refuse
  new prompts and tool calls at a reserve.` on standard error before the
  native starts.
- The help texts: the reserve flags keep that percentage of a window unused,
  and hooks refuse new prompts and tool calls at the reserve; the help names
  forms refused with a reserve on (and, for `codex-as`, that goals are off
  and that `app-server` is refused but for its schema generators);
  `claude-as` names Claude Code 2.1.296 or newer for reserves and `codex-as`
  codex-cli 0.161.0 or newer also with reserves, with no upper limit; the
  `codex-as` help names `app-server --startup-sign-out` among the forms it
  refuses in every launch.
- Every `codex-as` launch that can write sessions, with reserves or without,
  appends one byte to the account's lease file
  `<codex_home>/accounts/.locks/NAME.lock`, so that the check after a guarded
  run can tell that another launch of the account arrived during it; a
  launch that holds the lease alone first empties a file of 4096 bytes or
  more.
- `--info` styles its own words under the colour policy
  (`CODING_AGENT_KIT_COLOR`, `NO_COLOR`, `TERM=dumb`) for its standard
  output: the heading cyan, missing data yellow, and each window's use in
  the status line helper's colours (green, yellow from 70%, red from 90%).
  Stored emails and labels are never styled; piped or redirected output
  stays plain, so a preview that pipes it sets
  `CODING_AGENT_KIT_COLOR=always`. `--list`, `--labels` and `--show-config`
  stay plain.
- AGENTS.md describes the reserve guard as an exception to the rule that
  best effort falls back to plain native behavior: with a reserve on, a
  session without usage data, a guard failure on a prompt or a tool call and
  a form the hooks cannot cover block or are refused instead, apart from the
  Codex case in the known limits below, and hooks that the native does not
  run are reported where the kit can tell.

Fixed:

- The status line helper never replaces a stored reading by an older one:
  it keeps a stored window that has not reset when the incoming one has the
  same reset time and a lower percentage, an earlier reset time, or is
  absent, by the guard's rule, so a session whose last reply is older does
  not overwrite another session's newer reading. The usage file has no
  lock: two status lines that write it at the same instant can let an older
  reading replace a newer one until a run with a reading at least as new
  writes it again.
- The status line helper removes its temporary file when the write fails,
  not only when the rename does, and judges leftover temporary files of the
  usage file by the file times alone, which on a network home directory come
  from the server's clock.
- A metadata or usage file that another writer replaces while `--info` or a
  launcher reads it is read again, up to three opens, instead of being
  refused as unsafe.
- After a run, `codex-as` records for `--info` a snapshot whose window is
  reported above 100 percent, as 100 percent, where it skipped that
  snapshot, and finds the run's rollouts also when the file server's clock
  lags this host's.
- `codex-as` refuses `app-server --startup-sign-out` in every launch, with a
  reserve or without, as it refuses `logout`: it removes the account's
  `auth.json` and revokes its tokens.
- `codex-as NAME app-server generate-ts --out daemon`, and `daemon` after
  any other schema generator, is no longer refused as daemon management:
  there `daemon` is the generator's word.

Known limits: the guard is a soft limit. A reply that is streaming finishes;
usage data trails by one reply, and every agent running in parallel when a
reserve is reached finishes its reply and gets one more request to report
the denial, so the overshoot grows with the number of parallel agents. A
process that calls the provider itself, a native that a tool starts inside
the session, requests that no hook sees (compaction, Codex memory
consolidation and reviewers) and Codex tool calls outside `PreToolUse`
(`write_stdin`, hosted tools such as web search) go through, and a Codex
guard that ends without an answer (one that cannot start at all, or a Ctrl-C
while it starts) lets the event through, which the check after the run
reports where it can tell. Clients without the launchers (plain `claude` or
`codex`, IDE and desktop clients, native Windows) are unguarded. Claude Code
under a server-managed setting or, on WSL, a Windows registry policy that
sets `disableAllHooks` runs neither the guard's hooks nor its status line,
so such a launch is unguarded with no footer line and no blind refusal; a
guarded launch warns of it beforehand only when the cached server-managed
settings, which may be another account's, set it, and a later guarded
launch on the host warns of it only once a session has recorded the
account's usage since.
Once Codex has lost its trust of the guard's hooks, headless runs beside
another client of the account can each go unguarded: where the check after a
run cannot tell the run's sessions from that client's, it gives only a
notice and keeps the marker. The same notice can also come while every hook
runs, to a run that made no tool call or sent no prompt while another client
of the account worked. A TUI run that is otherwise alone counts as its own
the older sessions of the account that a client without a codex-as lease
(plain `codex`, the desktop app or an IDE extension, logged in as the same
ChatGPT user and workspace) continues during it, and a TUI session such a
`codex` starts in the run's directory, so their tool calls can give that
run the warning, which removes the marker, when the run made none.

## 0.8.0

Usage reserves: both launchers can keep a percentage of an account's 5-hour
and weekly limits unused, enforced by a new protected mode, and `claude-as`
can enroll accounts with Claude Code's own login. A minor release: it adds
launch flags, an own option, configuration tables and public paths, and
changes the help text. A launch with both reserves off, as by default, is
unchanged. A managed install takes it as a channel switch:
`"${XDG_DATA_HOME:-$HOME/.local/share}/coding-agent-kit/current/install.sh" --update --channel 0.8`.

Breaking changes:

- New public paths, which a copied install must include beside the 0.7
  ones: `lib/coding-agent-kit/reserve.py`, `gate.py`, `monitor.py`,
  `supervise.py`, `sandbox_linux.py` and `sandbox_macos.py`;
  `lib/codex-as/protect.py`, `gate.py` and `reader.py`; and
  `lib/claude-as/native.py`, `policy.py`, `bearer.py`, `provider.py` and
  `protect.py`. `codex-as` loads `reserve.py` and `protect.py`, and
  `claude-as` `reserve.py`, on every launch, so a copy without them prints
  `incomplete install at ROOT` for any launch; `claude-as` needs `native.py`
  once `<secrets_dir>/native-claude-accounts` exists (the first
  `--enroll-native` creates it), and a launch with a reserve needs the
  others and refuses the same way without them. Linked and managed installs
  and checkouts are unaffected, and no path moved.
- The configuration tables `[usage_reserve]` and `[claude_auth]` are read
  now. A 0.7 kit only warned about them as unknown keys; an invalid value
  in them (for example `five_hour = true`) now stops every launch, listing
  and completion with its error, as any other invalid key does.

Added:

- Usage reserves, per window and never combined: `--reserve-5h V` and
  `--reserve-weekly V` before `NAME`, in either order, each at most once,
  with the value as the next argument (`V` a number from 0 through 100, or
  `off`; no `=` form), for one launch; `[usage_reserve] five_hour, weekly`
  globally and `[usage_reserve.codex_accounts.NAME]` and
  `[usage_reserve.claude_accounts.NAME]` per account, in the configuration
  file. Each window resolves from the flag, then the account, then the
  global value, then off; an omitted value inherits and an explicit `off`
  overrides. Flags are never saved. 0 pauses at exhaustion and 100 never
  starts model work. A file meant for reserves warns
  `unknown key usage_reserve ignored` and protects nothing on an older kit.
- Protected mode, which a launch with a reserve on uses: the native's
  interactive TUI runs on a terminal of the launcher's own inside an OS
  boundary whose only intended network exit is a per-invocation request gate
  on a random loopback port (on Linux, Landlock limits the port number, not
  the address: the gate's port number is reachable at every address, remote
  ones included, and a process inside can accept outside connections on a
  port the system picks; on macOS only the gate's `localhost` port is
  reachable and every bind is denied). The native never runs outside the
  boundary: its version check, the pre-launch refresh and the session all
  run confined. Before the session starts, the native
  refreshes its credential behind a refresh gate that passes only the
  provider's sign-in host (and, for Codex, the workspace configuration
  bundle), and one model-free quota read of both windows of this account
  must pass. The gate admits a model request only with the account's
  credential, a reviewed model of its quota family and a fresh reading above
  both reserves, and reads quota about every 30 seconds (15 near a reserve).
  It connects through the proxy the native itself would use for HTTPS
  (`HTTPS_PROXY`, then, on macOS, the system HTTPS proxy and then
  `ALL_PROXY` for Codex, or `HTTP_PROXY` and then `ALL_PROXY` for Claude
  Code), captured once and never passed to the
  native; it goes direct only to a host that both natives' `NO_PROXY`
  readings exempt, and a proxy it cannot use (anything but a plain
  `http://` one) refuses the launch.
  It pauses, refusing new model requests and closing the admitted streams,
  when a window reaches its reserve, and also when it cannot tell: a reading
  older than 120 seconds, a missing or unattributed window, another account,
  a lost monitor or a stopped gate (restarted paused, at most 5 times in 10
  minutes). The native interface stays usable. Nothing resumes by itself:
  while paused the launcher says when the latest quota check passes, F12
  shows a one-use code, and typing it asks for a fresh check that must
  pass; the terminal's reports of a key's repeat or release, which the
  extended keyboard protocol Codex turns on sends, never cancel the code,
  and Ctrl-C, as a key or as that protocol reports its press, cancels the
  code and reaches the native.
  At exit every process left inside the boundary is ended.
- Protected mode requires Linux on x86_64 with Landlock ABI 6 or newer and
  seccomp (not WSL), or macOS 27.2 or newer on Apple silicon with
  `/usr/bin/sandbox-exec`, a root-owned `/bin/ps` and a startup self-test
  that passes on every launch, an interactive terminal, and codex-cli
  0.167.2 or newer, or Claude Code 2.1.322 or newer with a `native-login`
  account. These are minimums, never an exact release or an upper bound: an
  older release is refused (`... is older than the minimum ... protected
  mode needs`; a Codex pre-release counts as older than its release), and a
  newer one runs under the tables reviewed at the minimum, refusing or
  pausing whatever it adds that they do not know: options, commands,
  routes, models, plans, usage rows, Codex requirement keys and policy
  limits. Anything else is refused before the session starts, with one
  line, exit 1:
  `codex-as: usage reserve protection refused: REASON. (--reserve-5h off --reserve-weekly off launches unprotected)`
  or `claude-as: protected mode refused: REASON.` The boundary is the
  kit's own code (Landlock and seccomp through `ctypes`, a Seatbelt
  profile); nothing is installed.
- Protected `codex-as` runs only the interactive TUI with an allowlist of
  options parsed as codex-cli 0.167.2 parses them, and passes the prompt
  after `--`, so that no release runs a prompt word as a subcommand; every
  other subcommand, `resume` and `fork` included, is refused, while `/new`,
  `/resume` and `/fork` inside the TUI stay protected. It refuses API-key
  and FedRAMP logins, unreviewed plans and models, profiles and overrides
  of the keys it sets, and, before any model request, accounts whose
  managed requirements forbid what it sets (application network
  restrictions, network controls, provider, residency, base URL, credential
  store or `sqlite_home` pins, a requirement key outside the 46 that Codex
  0.167.2 reads, among others), naming the requirement. The gate forwards
  the workspace configuration bundle; one that forbids protected
  mode pauses a running session until a later bundle lifts it, also across
  a restart of the request gate. Protected codex-as never runs the native
  outside the boundary: `codex --version` runs inside one, and the boundary
  writes only the account home, the shared session state, the release's
  databases and any other `NAME_N.sqlite` Codex created in `<codex_home>`,
  never `packages/`, `config.toml`, hooks,
  MCP, skills, rules, agents, memories or the plugin staging in `.tmp`. A
  `codex`, or an interpreter of its nested `#!` lines, that the boundary
  could replace, a path the boundary can write inside the directory of the
  real `codex` file, a relative `#!` interpreter, a file on the way to
  `codex` that cannot be read, an empty, relative or writable `PATH` entry
  among those that supply the `python3`, `dirname` and `readlink` that
  `bin/codex-as` runs, `codex` and each `#!/usr/bin/env` command, or before
  them, a shared state entry in `<codex_home>` that is a link, an account
  without a saved login and missing native databases refuse; the latter
  refusal says what creates them and, under a release newer than the
  reviewed tables, that this release may no longer create them and that a
  kit release has to review it if that advice does not. On macOS the
  gate uses the system HTTPS proxy Codex uses, and PAC or WPAD refuses; an
  empty `NO_PROXY` exempts nothing. Codex's limit
  flags (`limit_reached`, `allowed` false) are attributed to the windows at
  100%: an exhausted window whose reserve is off neither refuses nor
  pauses, and flags that no window accounts for refuse the start and pause
  a run. Concurrent protected launches of one account take turns at the
  pre-launch refresh. Codex, its tools and its quota readers keep the
  caller's umask, and `NAME update` and `completion` stay plain `codex`.
- Protected `claude-as` supports Pro and Max accounts only: Claude Code
  applies no organization policy while its requests go through the gate, so
  an account whose recorded subscription is not Pro or Max, and every
  account on a machine that pins the sign-in organization, is refused with a
  message that names it and says to launch without reserves. It starts only
  once Claude Code has finished its first-run setup for the account
  (`hasCompletedOnboarding` true in its `.claude.json`): those first-run
  screens test the connection to Anthropic's servers through the gate, which
  opens no tunnel there, and Claude Code exits when the test fails. Until
  then, as after a new enrollment, a launch with reserves is refused
  (`onboarding_incomplete`) before the gate or Claude Code starts, saying to
  launch once unprotected and finish those screens first, with
  `claude-as --reserve-5h off --reserve-weekly off NAME`: a plain
  `claude-as NAME` is protected too when the configuration file sets a
  reserve. A nonempty `CLAUDE_CODE_POWERUP_ONBOARDING`, which shows those
  screens again, refuses too. Print, resume, settings, remote and
  background forms and every command are refused, and a one-word first
  operand that starts with an ASCII letter or digit reaches Claude Code
  with a trailing space, so that a command a newer release adds cannot
  run, while any other first operand (`/review`, `@notes.md`) reaches it
  as typed;
  hooks, stdio MCP servers and plugins run inside the boundary. As in
  protected `codex-as`, the gate and the monitor run the base interpreter of
  the launcher's Python, and a launch is refused when that Python, the
  launcher's own `python3` or the kit lies inside a path the boundary can
  write (a kit checked out inside the project, or a workspace virtual
  environment first on `PATH`, for example); while the run lasts, the
  launcher runs commands by name only from the system directories.
  Protected claude-as never runs Claude Code outside the boundary: its
  version check runs confined, and a Claude Code (or its `#!` interpreter)
  that the session could replace refuses the launch. It refuses a launch
  when the `PATH` entry that supplies `dirname`, `readlink`, `python3`,
  `claude` or the command of its `#!/usr/bin/env` line, or an entry
  searched before it, is empty, relative or boundary-writable, or when that
  line sets `PATH`. After another account signs in, a protected Claude
  session stops reading the signed-out login's quota: a quota read stops
  before its usage request once the profile shows another account, and the
  passing-check line appears only once the enrolled account is back. A
  model family with a weekly limit of its own in the usage report (Opus,
  Sonnet, or a model-scoped weekly row) is paused alone, while the session
  and the families not paused run, once that limit is at or below the
  weekly reserve or unavailable: its requests are refused, its running
  streams closed, and it stays paused, also after its weekly reset, until a
  continuation (F12, which the launcher offers while any family is paused,
  also while the session runs) passes for it or no longer finds its limit;
  a family at its limit at start-up starts paused, and the start-up line
  names it. Rows of credits, extra usage and other applications in the
  usage report, and its informational rows (a flag for the web interface,
  the weekly window's use split by surface, the extra-usage credit pool in
  money amounts, and a view of `limits` entries by their index), are
  ignored, its `limits` list counts with the five-hour and weekly windows,
  and the refusal and the pause line for a row the kit has not reviewed
  name the rows. A usage window not started yet counts as available: 0% used with
  no reset time. So does a five-hour or weekly row the report gives as
  empty (`null`), unless a `limits` entry reports that window, which then
  decides; the report does that whenever it names no such window for the
  account, also while the account is in use, and that window's reserve
  then has nothing to check until a report names it. A window the report leaves out is
  unavailable. Local settings files, a native-login account's
  `.claude.json`, the parent of `<secrets_dir>` and the directories above
  it, `codex-as`'s `<codex_home>` and its `.tmp` and the parents of
  `<codex_home>` and `<secrets_dir>`, and the parent of the account metadata
  directory may be group-writable when the group is your user private
  group without an access ACL; their refusals name the file or directory
  and suggest `chmod go-w`. A launch
  is refused when the account's token, after the pre-launch refresh,
  expires within fifteen minutes, and the start line names the time it
  expires, when the session needs a relaunch. The status line keeps working
  with `CODING_AGENT_KIT_CLAUDE_PID` set to the native's pid, and
  `CODING_AGENT_KIT_USAGE_FILE` is not passed.
- `claude-as --enroll-native NAME`: Claude Code's own login for an account,
  in its own configuration directory
  `<secrets_dir>/native-claude-accounts/NAME/config` with the registration
  `account.json` beside it. The first run prints the two commands to sign
  in (`CLAUDE_CONFIG_DIR=... claude auth login`, then `auth status`); the
  next shows the login, asks for confirmation and then names the launch
  that finishes Claude Code's first-run screens, which protected mode
  needs: `claude-as --reserve-5h off --reserve-weekly off NAME`, which is
  unprotected whatever the configuration file sets. Select the account with
  `[claude_auth.accounts.NAME] mode = "native-login"` (the default mode is
  `"setup-token"`). Claude Code keeps and refreshes the credential; the
  launcher never reads, copies or stores it (only the protected-mode gate
  reads it, in memory), injects no token and inherits nothing of the daily
  `~/.claude`.
- Completion of the reserve flags, their values and the account after them,
  and of `claude-as --enroll-native NAME`, in Bash and zsh.
- Test suites for the new modules, each with its entry point in
  `tests/run.sh` and a pre-commit hook scoped to its sources:
  `tests/reserves.sh`, `reserve-completion.sh`, `sandbox.sh`, `gate.sh`,
  `supervise.sh`, `codex-reserve.sh` and `claude-reserve.sh`. Cases that need
  the boundary, a PTY or a real native at the minimum release or newer skip
  with the reason where the host lacks them. `tests/test-entrypoints.sh` also checks that every entry
  point is in the suite list of `tests/run.sh` and that every
  `tests/test_*.py` has an entry point.

Changed:

- Both help texts describe the reserve flags, and the `claude-as` help
  `--enroll-native`; the `codex-as` help names the higher minimum Codex
  release that reserves need, with no upper limit.
- Both launchers start `python3 -I -B -S`, so no site-packages or `.pth`
  file of the `python3` found on `PATH` (a virtual environment's included)
  runs in the launcher.
- Bash completion after `NAME` hands the native completion the command line
  from `NAME` on, with the cursor and the current and previous words adjusted
  to it.
- AGENTS.md records protected mode's scoped exceptions to the dependency
  rules: per-invocation gate and monitor processes, the gate as a protocol
  client, the kit's own boundary code, and refusing instead of falling
  back; protected mode keeps the rule of minimum versions, with no upper
  bound, because whatever a newer release adds fails closed.

Known limits: with live accounts, protected `codex-as` has been exercised
only on the refusal of a workspace account whose requirements set network
controls; protected sessions are covered by the suites with real Codex
against local fixtures. Protected mode confines the invocation, not later
use of what it wrote: everything a protected session could write (the
workspace, the natives' account homes and shared session stores, the
private temporary directory) is untrusted afterwards, since Git hooks,
direnv, editor settings or a sync root can run or carry it outside any
boundary.

## 0.7.7

- `codex-as` takeover recovery no longer stays pending when a thread's rollout is
  gone but its metadata is left, as after removing a rollout by hand or a native
  delete interrupted after removing it. The daemon still reads such a thread and
  lists it under its session, but refuses to archive or unarchive it, because
  both move the rollout. A record whose session is in that state is removed with
  a warning, as for a deleted session (`session UUID was deleted or has no saved
  history left`), after the spawned agents still listed under the session get
  their saved visibility back. A spawned agent in that state is left as it is,
  with a warning, and recovery completes. The deletion test still needs no
  rollout of the thread left in shared storage, now searched through linked
  folders too, and also accepts a daemon that reads the thread from metadata
  whose rollout path no longer exists. A refusal for any other reason, or a path
  that cannot be checked, still keeps the record.
- A pending takeover's message now includes its reason when codex-as wrote it,
  such as a refused daemon request or a folder of shared storage that cannot be
  searched, named by its path. Other errors still show no text of their own.

## 0.7.6

- `codex-as` takeover recovery no longer stays pending after a deletion. A saved
  agent deleted since the takeover was interrupted made recovery archive a thread
  that no longer exists. The daemon refused, so that session could not be resumed
  and the picker warned on every launch. Native delete removes a thread with its
  spawned subtree. Recovery now skips a saved agent that is gone from the
  session's subtree and passes the same deletion test as a session, below. An
  agent merely missing from the listing still keeps the record.
- A recovery record whose session was deleted is removed with a warning
  (`session UUID no longer exists`). This requires both that the root daemon
  refuses to read the session and that no rollout of it is left in shared
  storage, which native delete removes before it succeeds. A refused read alone,
  or a folder that cannot be searched, keeps the record.

## 0.7.5

- Fix `codex-as` session takeover with a root daemon from Codex 0.166.0 or
  newer. There, `thread/unarchive` also restores the session's archived spawned
  agents, even one archived on its own. Taking over a session with such an agent
  left that agent visible and the takeover pending. Every retry failed again, and
  only removing the recovery record let the session launch. Restore now archives
  or unarchives each spawned agent until the subtree matches what its record
  saved, under both the old and the new native behavior. Re-running the same
  command completes a takeover that an earlier release left pending. Recovery
  never archives an agent that the root daemon has loaded, together with any of
  its agents, because that would end its work. Such an agent stays visible with a
  warning.
- The real-Codex test suite accepts Codex 0.167.0's atomic `auth.json`
  replacement. Tokens still land in the linked secret, which may get a new inode
  but stays an owned 0600 file with one link; the native lock files
  (`auth.lock`, `codex-NAME.json.lock`) are allowed. Releases 0.163.0, 0.166.0
  and 0.167.0 pass, including takeover between a 0.163.0 and a 0.167.0 daemon or
  client.

## 0.7.4

- Show the tokens the session has used in the Claude status line, counted as
  Codex's `used-tokens` counts its thread: `13.7M used` is the input not read
  from the prompt cache plus the output of every response in the session's
  transcript and its subagents' transcripts. Claude Code reports no such
  total, so the helper reads the transcripts itself, incrementally, and keeps
  offsets and sums in one private cache file per session under
  `${XDG_CACHE_HOME:-~/.cache}/coding-agent-kit/statusline/`. A long session
  seen for the first time catches up 16 MiB per refresh and shows
  `13.7M+ used` meanwhile; any failure omits the segment.
- Show the 5-hour limit left beside the weekly one, and label both as Codex
  does: `5h 88% left | weekly 58% left` (0.7.3 printed `week 58% left`).
- Drop the context token counts that 0.7.3 added: the context segment is
  `ctx 38%` again. Token counts use Codex's compact form (`1.23K`, `13.7M`).

## 0.7.3

- Show the weekly rate limit left in the Claude status line, as Codex does:
  `week N% left` is 100 minus the rounded `rate_limits.seven_day` usage, so
  `week 42%` becomes `week 58% left`. Its colour still follows the share used
  (yellow at 70%, red at 90%), and absent or invalid windows are still omitted.
- Show the tokens in the context window and its size beside the context share:
  `ctx 75k/200k 38%`, from Claude Code's `context_window.total_input_tokens`
  and `context_window_size`. The share alone is shown when either count is
  missing or invalid, and `ctx ?` before the first response as before. Claude
  Code reports no running session total, so none is shown.

## 0.7.2

- Add optional semantic ANSI colours to the Claude status line using the existing
  `CODING_AGENT_KIT_COLOR=auto|always|never` policy. Captured output stays plain in
  `auto`; a non-empty `NO_COLOR` or `TERM=dumb` disables colours even in `always`.
  Context and weekly usage turn yellow at 70% and red at 90%. Displayed text and
  the default plain formatter output are unchanged.

## 0.7.1

- Show Claude Code's native seven-day rate-limit usage as `week N%` in the
  status line, alongside the existing context usage and estimated session cost.
  Missing or invalid weekly windows are omitted; valid zero usage is displayed.
  The helper reuses its existing window validation and makes no network calls.

## 0.7.0

Shorter launcher options and a version, and the kit becomes Unix-only. A
minor release: it adds options and changes the help text and a hint, which
are public, and it removes `install.ps1`, which breaks native Windows only.
Every 0.6 spelling still works. A managed install takes it as a channel
switch: `"${XDG_DATA_HOME:-$HOME/.local/share}/coding-agent-kit/current/install.sh" --update --channel 0.7`.

Breaking changes:

- Native Windows is no longer supported: `install.ps1`,
  `tests/managed-install.ps1`, `tests/run.ps1` and the Windows CI job are
  removed, and `tests/contract.sh` no longer pins `install.ps1`. There the
  kit installed only the three Claude Code helpers, with no account
  switching. v0.6.x is the last line with `install.ps1`: its installs keep
  working, frozen at their release, and
  `pwsh -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\coding-agent-kit\install.ps1" -Uninstall -Purge`
  removes one. Its `-Update -Channel 0.7` fails, since no 0.7 release has
  an `install.ps1`. Linux and macOS, WSL included, keep `install.sh`, its
  managed root and its commands unchanged.
- The bootstrap URL of `install.ps1` on `main`,
  `https://raw.githubusercontent.com/FridrichMethod/coding-agent-kit/main/install.ps1`,
  is gone for every channel, 0.6 included, from the commit on `main` that
  removed the file, before any 0.7 tag: a new 0.6 install, or a
  `-Reinstall` repair from a fresh download, as the 0.6 README shows them,
  fails with HTTP 404. Download the file from the `v0.6.0` tag instead,
  `https://raw.githubusercontent.com/FridrichMethod/coding-agent-kit/v0.6.0/install.ps1`,
  and run it as before with `-Channel 0.6`; it installs the newest 0.6
  patch. The channel is needed once a 0.7 tag exists, because the default
  is the newest release's line, which has no `install.ps1`. A script that downloads `install.ps1`
  from `main` fails as soon as `main` has this change, so point it at that
  tag or drop the Windows install first.

Added:

- Shorter names and short forms of the launchers' own options, still only
  as the first argument, by exact match and with the same arguments: `-h`
  for `--help`, `-l` and `--list` for `--list-accounts`, `--labels` for
  `--account-labels`, `-i NAME` and `--info NAME` for
  `--account-info NAME`, and `claude-as --label NAME [LABEL]` for
  `--set-label`. The older spellings stay accepted for good. No short form
  can collide with a native option: an account name never starts with
  `-`, and everything after `NAME` goes to the native CLI as before.
- `--version`, also `-V` and `-v`, as the only argument prints the kit's
  release and how it is installed on stdout, never styled:
  `coding-agent-kit X.Y.Z (FORM)`. FORM is `managed vX.Y.Z, channel X.Y`
  for a release of a managed root, judged from the directory the launcher
  resolves to and the root's `channel` file (the channel is left out when
  that is missing or malformed), `checkout ROOT` when `ROOT/.git` exists,
  `files ROOT` otherwise, or `unknown`. It is plain shell like `--help`:
  no `python3`, no `git`, no native CLI and no write. `NAME --version`
  still prints the native version. The release is a literal in each
  launcher, `_codex_as_version` and `_claude_as_version`; a test, run by
  the new `release-version` hook whenever `CHANGELOG.md` or a launcher
  changes, keeps both equal to the first heading of this file. The same
  test keeps a release tag equal to them:
  `KIT_RELEASE_TAG=vX.Y.Z tests/config.sh -k ReleaseVersion` checks a tag
  before `git tag vX.Y.Z` puts it on HEAD, against the `CHANGELOG.md` and
  both launchers committed in HEAD, so a bump that is not committed yet
  fails it. CI, which now also runs on pushed `v*` tags, checks each
  `vX.Y.Z` tag on the commit against its `CHANGELOG.md`; only that run
  (`GITHUB_REF_TYPE=tag`) checks tags already on HEAD, so a wrong tag
  never refuses the commit of the patch that fixes it.
- Completion of the own options: a first argument that starts with `-`
  offers `--help`, `--version`, `--list`, `--info`, `--labels`,
  `--show-config` and, for `claude-as`, `--label`. After `-i`, `--info` or
  `--account-info`, and `claude-as --label` or `--set-label`, the next
  argument completes account names, in zsh in the group `Codex accounts`
  or `Claude accounts`, so a preview keyed on those groups applies. The
  completions keep calling `--list-accounts` and `--account-labels`, so
  they also work against an older launcher.
- A dash word in the first argument that is not an own option is refused
  with a hint,
  `codex-as: -c is not a codex-as option; native options go after NAME (codex-as NAME -c ...)`,
  with the exit status of an invalid account name as before (2 for
  `codex-as`, 1 for `claude-as`); nothing starts. The hint echoes only
  the part before the first `=`, since a value or a secret may follow it.
  A word with characters other than ASCII letters, digits and
  `_=.,:/@+-`, or whose part before `=` holds `sk-` in any case or names
  an own option, keeps the plain invalid-name message, so it is never
  echoed.

Changed:

- The help lists the new names, under `Own options, only as the first
  argument`, and says that `NAME --version` prints the native version.
- `-h`, `--version`, `-V` and `-v` as the first argument were invalid
  account names; now they print the help or the kit's version. With more
  arguments a version flag is still an invalid account name, while `-h`,
  like `--help`, ignores them.
- The `--info` line of a Claude account without a label reads
  `not set (claude-as --label NAME LABEL)`, and the enrolment messages
  about a label point at `claude-as --label`.
- After an own option and its arguments the completions offer nothing,
  where they offered the native arguments before.

## 0.6.0

The kit installs and updates itself. A minor release: it adds the managed
install with its commands, paths and exit code 75, `install.ps1`, and the
environment variable `CODING_AGENT_KIT_REPO_URL`, and an `install.sh` with
no checkout next to it, as when piped to `sh`, now installs instead of
refusing. A checkout's `install.sh` links that checkout as in 0.5.0.

Added:

- A managed install that follows a channel, a `MAJOR.MINOR` line:
  `curl -fsSL https://raw.githubusercontent.com/FridrichMethod/coding-agent-kit/main/install.sh | sh -s -- --channel 0.6`
  installs the highest `v0.6.PATCH` release, and
  `"${XDG_DATA_HOME:-$HOME/.local/share}/coding-agent-kit/current/install.sh" --update`
  later moves to a newer patch of the remembered channel only, never to
  another minor line; `--uninstall` removes its links and `--purge` also
  the managed root. These commands are the stable interface for repositories
  that install the kit, so they no longer need to carry it as a submodule.
- `install.sh` runs as a managed install when no checkout is next to it,
  with `--managed`, `--channel MAJOR.MINOR`, `--update` or `--purge`, and
  always in a release of its managed root,
  `${XDG_DATA_HOME:-~/.local/share}/coding-agent-kit/`: `repo.git`, a bare
  clone; `releases/vX.Y.Z/`, exported release trees, the current one and the
  one before it; `current`, a link to one of them, replaced by a rename;
  `channel` and `prefix`, the remembered channel and `--prefix`; and
  `.lock`. It links `PREFIX/bin/{codex-as,claude-as}`, the bash and zsh
  completions and `~/.claude/coding-agent-kit/{statusline,notify,check-git-hooks}.cjs`,
  the home-relative helper paths, to `current/`, with the ownership and
  Stow-folding refusals of a checkout install, and prints the home-relative
  helper commands for `settings.json` when it places a link.
- The channel: `--channel` picks the highest `vMAJOR.MINOR.PATCH` tag and is
  remembered; without it a first install takes the newest release's line;
  a different `--channel` switches, also to an older line. `0.6` is the
  first channel with managed installs; `--channel` refuses older ones.
- A run lists the tags with `git ls-remote`, exports the release it chose
  and hands over to that release's own `install.sh --activate`, which checks
  every destination before anything changes, renames `current` over to its
  release, keeps the previous release, removes older ones and places the
  links that are not yet right. Once installed, a bootstrap or checkout
  `install.sh` hands every run to `current/install.sh`, so only released
  code changes an install. A launcher resolves to its physical release, so
  a switch leaves running sessions on the release they started with.
- A run with nothing to change writes nothing and prints one line,
  `coding-agent-kit: vX.Y.Z is already current (channel X.Y).`
- The lock: one run at a time holds `flock` on `.lock`; another exits 75
  with nothing changed. Where the file system has no `flock` (some NFS and
  Lustre mounts), the lock is the directory `.lock.d` with its host, pid
  and time; one left behind counts as gone when its pid is gone on its host
  or after an hour.
- Every network git call is bounded: a transfer below 1000 bytes/s for 60 s
  fails, ssh gives up after 30 s without a connection or a minute without an
  answer unless git is told how to run ssh, and each call ends after 300 s
  where `timeout` exists, so a stalled repository cannot keep the lock.
- `--reinstall` (`-Reinstall`) repairs a broken installed release: it runs
  without handing over to `current/install.sh`, exports the newest patch of
  the channel again from a fresh clone and hands that release's
  `--activate` the switch.
- `install.ps1`, the managed install on native Windows, where only the
  helpers run: the same channel, update, lock and exit-code rules with
  `-Channel`, `-Update`, `-Uninstall` and `-Purge` (also spelled
  `--channel`, `--update`, `--uninstall` and `--purge`), a managed root in
  `$env:LOCALAPPDATA\coding-agent-kit\` whose `current` is a file naming the
  release and whose `install.ps1` is the current release's copy and the
  entry point for `-Update`, and copies of the three helpers in
  `$HOME\.claude\coding-agent-kit\`. A copy there is its own when it equals
  the helper of a release in the managed root. It stages all copies before
  renaming them, retries a rename for 1.5 s while another process has the
  file open, and reports exit 75 only for a sharing or lock violation that
  lasts a second. It needs PowerShell 7 and Git.
- `CODING_AGENT_KIT_REPO_URL` replaces the repository a managed install
  clones and lists, otherwise the one its managed root was cloned from.
- `tests/managed-install.sh` and `tests/managed-install.ps1` drive both
  managed installs against a local repository with release tags, with no
  network: bootstrap, channels, updates, the lock, a running launcher across
  a switch, refusals, uninstall and purge.

Changed:

- `install.sh` piped to `sh`, or run from a directory without the kit, is
  the managed bootstrap; 0.5.0 refused it as `not a complete
  coding-agent-kit checkout`. Its work now starts on its last line, so a
  truncated download runs nothing.
- `install.sh --help` adds the managed forms after its unchanged first line.
- Every test entry point also unsets `CODING_AGENT_KIT_REPO_URL`.
- `tests/contract.sh` also pins `install.ps1` and its `#Requires -Version
  7.0` line.
- `tests/run.ps1` also runs `tests/managed-install.ps1` and needs `pwsh`.

## 0.5.0

The kit stops naming its consumers and narrows its public contract. A minor
release: the CI job names and the two helper test files leave the contract.
No behavior change in the launchers, libraries, completions, helpers and
`install.sh`, which behave as in 0.4.0, and no file moved.

Breaking changes:

- The CI job names `Linux behavior and lint`, `macOS system Bash behavior`
  and `Windows native PowerShell behavior` are no longer part of the public
  contract, and `tests/contract.sh` no longer checks them. A consumer that
  gates on them checks them itself.
- `tests/claude-customizations.cjs` and `tests/fixtures/claude-settings.json`
  are no longer public paths, and `tests/contract.sh` no longer pins them.
  They are the kit's own tests; a consumer tests its own Claude settings
  itself.

Changed:

- `tests/fixtures/claude-settings.json` holds only the Claude Code wiring of
  the three helpers instead of a byte copy of one consumer's settings. Each
  command has the home-relative form
  `node -e "require(require('os').homedir() + '/.claude/coding-agent-kit/NAME.cjs').main()"`,
  which README.md now describes for a `settings.json` shared by machines with
  different home directories, with each helper's exported `main`.
- The location and `install.sh` refusal tests that modeled one consumer's
  layout use a generic link farm, `HOME/pkgs/coding-agent-kit/` with the kit
  checked out at its root, with the same assertions.
- The colour tests no longer check that the colour variable 0.2.0 replaced
  with `CODING_AGENT_KIT_COLOR` is ignored.
- AGENTS.md and README.md describe the public contract without naming a
  consumer: the linked paths, the help text, the `--account-labels` and
  `--account-info` formats and the rest of the contract change only in a
  minor release, and since consumers may track patch tags automatically, a
  patch never changes one.

## 0.4.0

Claude usage is recorded at last. A minor release: `claude-as` passes its child
one more environment variable.

Fixed:

- `helpers/statusline.cjs` recorded no Claude usage at all: it required
  `CLAUDE_CODE_OAUTH_TOKEN` to hash to `CODING_AGENT_KIT_TOKEN_ID`, and Claude
  Code (2.1.307 checked) passes that token to none of the commands it starts,
  the status line included.

Changed:

- `claude-as` also passes `CODING_AGENT_KIT_CLAUDE_PID`, its own pid, which
  stays the session's because it execs claude, and drops an inherited value
  first. The status line records only when the claude with that pid runs it,
  directly or behind one shell; a claude started inside the session has a
  pid of its own and records nothing. A visible token must still hash to the
  identifier.
- Every test entry point also unsets `CODING_AGENT_KIT_CLAUDE_PID`.
- `ci.yml` also runs on pushes to `ci/**` branches, and AGENTS.md lets agents
  land a change that way, with no pull request, once every check is green.

## 0.3.0

Account details for previews and people: each launcher keeps a small,
offline metadata cache per account, and new queries print it without opening
a credential. A minor release: it adds environment variables, state files,
an enrolment prompt, help lines and queries.

Added:

- `codex-as --account-info NAME` and `claude-as --account-info NAME` print an
  account's last-seen details: the Codex email and plan, the Claude label, and
  the 5-hour and weekly usage with their reset times and the age of the
  snapshot, or `not recorded yet`. `--account-labels` prints `NAME<TAB>LABEL`
  lines (the email for Codex, the label for Claude). Both are metadata only:
  no directory is created, no preflight or native CLI runs, no credential is
  opened, and only allow-listed fields are printed, with control characters
  removed.
- The cache lives in `${XDG_STATE_HOME:-~/.local/state}/coding-agent-kit/accounts/`
  (0700): `codex-NAME.json` (written by `codex-as`), `claude-NAME.json`
  (`claude-as`) and `claude-NAME.usage.json` (`helpers/statusline.cjs`), each
  0600, replaced atomically and only when it changes. No token is stored.
  `Config.state_dir` in `lib/coding-agent-kit/config.py` names it; it is not a
  configuration key.
- `codex-as` records the email and plan from the account's `id_token` at each
  launch and, after each run, the last rate-limit snapshot of the run's own
  rollouts (the thread it resumes, never a fork's source, or one this account created),
  best effort and without changing the exit code. New module
  `lib/codex-as/usage.py`.
- `claude-as` asks for an optional label when it creates an account, after
  the confirmation and before any token exists, and saves it after the token;
  control characters, more than 100 characters and anything containing
  `sk-ant-` are refused. `claude-as --set-label NAME [LABEL]` sets, asks for
  or (empty) clears the label of an existing account.
- `claude-as` passes its child `CODING_AGENT_KIT_USAGE_FILE` and
  `CODING_AGENT_KIT_TOKEN_ID` (the first 16 hex digits of the token's
  SHA-256), dropping inherited values. `helpers/statusline.cjs` exports
  `recordUsage` and records the session's `rate_limits` there only while
  `CLAUDE_CODE_OAUTH_TOKEN` hashes to that identifier, into an owned 0700
  directory, never on Windows; its printed status line is unchanged.
- New shared module `lib/coding-agent-kit/accounts.py`, the cache.
- A configuration whose `secrets_dir` is the cache directory is refused,
  since the cache's `codex-NAME.json` would replace the credential of that
  name; a cache directory that is `secrets_dir` through a link is never read
  or written.

Changed:

- The zsh completions run `--account-labels` and show each account's email
  or label as its description; Bash still completes bare names.
- Both `--help` texts gain two lines for the new queries.
- `bin/codex-as` accepts `--account-labels` alone and `--account-info NAME`;
  other arities stay invalid account names.
- Every test entry point also unsets `CODING_AGENT_KIT_USAGE_FILE`,
  `CODING_AGENT_KIT_TOKEN_ID` and `XDG_STATE_HOME`.
- The tests that model a dotfiles host follow its layout from October 2026:
  the kit checked out at the root of dotfiles' own `coding-agent-kit` package.

Known limits: Codex usage comes from Codex's internal rollout format, misses
a session switched inside Codex, skips compressed rollouts, can miss this
account's new session past 64 other accounts' rollouts of the run, and can
count a thread this account created that another account resumed during the
run.
Claude usage exists only for Pro and Max subscribers, after the first API
response, in sessions that render a status line.

## 0.2.0

coding-agent-kit becomes a standalone install. The launchers find their own
files, an optional configuration file replaces the hard-coded paths and
executables, and `install.sh` links the commands. Without a configuration file
`codex-as` and `claude-as` pass the same arguments, environment, files and
links to Codex and Claude Code as in 0.1.0.

Added:

- `install.sh [--prefix DIR] [--uninstall]` links `bin/codex-as` and
  `bin/claude-as` into `DIR/bin` (default `~/.local`), the Bash completions into
  `${BASH_COMPLETION_USER_DIR:-${XDG_DATA_HOME:-~/.local/share}/bash-completion}/completions`
  and the zsh completions into `DIR/share/zsh/site-functions`. It replaces or
  removes only its own links, whose text starts with the checkout's physical
  path as `pwd -P` prints it (also after their target moved within it); a
  link made through another spelling of that path is not its own. Before
  changing anything it refuses every other existing path, including relative
  links such as Stow's, any destination reached through a relative directory
  link below `$HOME` or the parent of `DIR` (a Stow fold or a hand-made
  relative alias; absolute aliases, `$HOME` itself and the links above it
  are accepted), and any destination whose nearest existing parent is not a
  writable directory. `--uninstall` changes nothing when one of its own links
  is in a directory it cannot write or a directory on the way cannot be
  searched. It prints the zsh `fpath` line and the Claude Code helper
  commands, and never writes a configuration file.
- An optional configuration file, `CODING_AGENT_KIT_CONFIG` or
  `${XDG_CONFIG_HOME:-~/.config}/coding-agent-kit/config.toml`, with the keys
  `codex`, `claude`, `codex_home` (default `~/.codex`) and `secrets_dir`
  (default `~/.secrets`). It must be owned by you or root and not writable by
  others (group-writable only for your user private group, which is your
  login group in the password database, also in a `newgrp` or `sg` shell,
  and then without an access ACL; on NFSv4 every group-writable file or
  directory counts as having one), and so must the directories on its way,
  up to `$HOME` (or its resolved path) or `/`; a symlink on its way must be
  yours or root's. Values with control characters (C0, DEL and C1) are
  refused; unknown keys only warn. See `docs/configuration.md`.
- `codex-as --show-config` and `claude-as --show-config` print the effective
  values and where they came from. `codex-as --list-accounts` prints the
  account names, like `claude-as --list-accounts`. Neither starts a native CLI.
- The launchers resolve their own symlinks (at most 40) to the kit root and run
  `lib/<tool>/launch.py` there, so linked, copied and Stow-managed installs all
  work. An incomplete install prints `incomplete install at ROOT` instead of a
  traceback.
- Tests: `tests/test_config.py` (runner `tests/config.sh`) for the loader and
  the launchers' location, `tests/standalone-e2e.sh` for an install from a
  plain clone, and `tests/contract.sh` for the public contract.

Changed:

- `--help` names the configurable `<secrets_dir>` and `<codex_home>` with their
  defaults, adds a `Configuration:` line, and ends with
  `Details and manual repair: ROOT/docs/account-launchers.md`, or with the
  GitHub URL of that file when the launcher has no kit around it.
- With a configured `codex_home`, root help, version, `update` and
  `completion` run with `CODEX_HOME=<codex_home>`, and an inherited `CODEX_HOME`
  equal to it is accepted.
- `codex-as` checks the parents of `codex_home` and of `secrets_dir`,
  `claude-as` the parent of `secrets_dir`. Both are `$HOME` by default, checked
  as before. A missing parent, `$HOME` included, or one below a regular file,
  is now named (`PARENT does not exist; ...`) instead of the generic
  `missing, unreadable or malformed ...` message.
- The configuration location is looked up even without a file. A missing file,
  or a path component that is a regular file, means the defaults; any other
  failure to open it (an unreadable file, an unsearchable `~/.config` or
  `$XDG_CONFIG_HOME`, a symlink loop) is an error, so it stops every launch,
  `--list-accounts` and completion, where 0.1.0 never looked there.
- `claude-as` catches the same errors at the top level as `codex-as`, so none
  ends in a traceback; for example `claude-as NAME --settings ~unknown/x` now
  prints the one-line `missing, unreadable or malformed ...` message.
- An unset or relative `HOME` fails with `TOOL: HOME must be set to an
  absolute path.`, for `--list-accounts` too.
- `claude-as` with a missing `lib/claude-as/launch.py` prints the
  incomplete-install message and exits 1 (it exited 2 with Python's error).
- `tests/run.sh --ci` requires zsh, and the Linux CI job installs it and GNU
  Stow and fails if the folded Stow cases of `tests/standalone-e2e.sh` did
  not run. The Windows job no longer sets up Python.
- `tests/claude-customizations.cjs` takes the helper directory from each
  fixture command instead of assuming `~/.claude/dotfiles`.

Breaking changes:

- Every launcher, library, completion and helper file moved; see the table
  below. A consumer that links files must use the new paths.
- `DOTFILES_COLOR` is no longer read. Use
  `CODING_AGENT_KIT_COLOR=auto|always|never`; `NO_COLOR` and `TERM=dumb` work
  as before.
- The launchers no longer run `~/.local/lib/<tool>/`. They run `lib/<tool>/`
  beside their own `bin/` after resolving symlinks, so a copied launcher needs
  `PREFIX/lib/{codex-as,claude-as,coding-agent-kit}/` beside `PREFIX/bin/`.
- The `--help` pointer `~/dotfiles/docs/account-launchers.md` is gone (see
  Changed).
- The completions get account names from `codex-as --list-accounts` and
  `claude-as --list-accounts`, so the launchers must be on `PATH`. The old
  listing `check.py accounts` still works for shells opened before an update.
- `codex-as --list-accounts` and `codex-as --show-config` are no longer
  refused as invalid account names, and `claude-as --show-config` is no longer
  taken as an account name.
- `claude-as` refuses account names that start with `-`, as `codex-as` does:
  `claude-as -x`, `claude-as -h` or `claude-as --version` prints `claude-as:
  invalid account name (ASCII letters, digits, _ or -; no leading -).` and
  exits 1 instead of offering to enrol an account of that name. Every invalid
  name now gets this message, which `codex-as` already printed.
- The AI config sync engine moved back to dotfiles: `lib/config_sync.py`, the
  four `*-sync` launchers, `lib/sync-runtime.sh`, `setup-sync.*`,
  `requirements-sync.txt`, their suites and fixtures and `docs/config-sync.md`
  are removed. The kit needs no `tomlkit`, only the Python 3.11+ standard
  library and Node.js 22+.
- The test entry points unset `CODING_AGENT_KIT_CONFIG`,
  `CODING_AGENT_KIT_COLOR`, `XDG_CONFIG_HOME` and `NO_COLOR` instead of the
  dotfiles knobs, and the knob-hygiene check covers `CODING_AGENT_KIT_*` names.

Paths, 0.1.0 to 0.2.0:

| 0.1.0 | 0.2.0 |
| --- | --- |
| `common/codex/.local/bin/codex-as` | `bin/codex-as` |
| `common/claude/.local/bin/claude-as` | `bin/claude-as` |
| `common/codex/.local/lib/codex-as/launch.py` | `lib/codex-as/launch.py` |
| `common/codex/.local/lib/codex-as/check.py` | `lib/codex-as/check.py` |
| `common/codex/.local/lib/codex-as/layout.py` | `lib/codex-as/layout.py` |
| `common/codex/.local/lib/codex-as/handoff.py` | `lib/codex-as/handoff.py` |
| `common/claude/.local/lib/claude-as/launch.py` | `lib/claude-as/launch.py` |
| `common/codex/.local/share/bash-completion/completions/codex-as` | `completions/bash/codex-as` |
| `common/claude/.local/share/bash-completion/completions/claude-as` | `completions/bash/claude-as` |
| `common/codex/.oh-my-zsh/custom/completions/_codex-as` | `completions/zsh/_codex-as` |
| `common/claude/.oh-my-zsh/custom/completions/_claude-as` | `completions/zsh/_claude-as` |
| `common/claude/.claude/dotfiles/statusline.cjs` | `helpers/statusline.cjs` |
| `common/claude/.claude/dotfiles/notify.cjs` | `helpers/notify.cjs` |
| `common/claude/.claude/dotfiles/check-git-hooks.cjs` | `helpers/check-git-hooks.cjs` |
| `common/claude/.local/bin/claude-settings-sync` | removed |
| `common/codex/.local/bin/codex-config-sync` | removed |
| `common/codex/.local/bin/codex-instructions-sync` | removed |
| `common/codex/.local/bin/codex-rules-sync` | removed |
| `lib/config_sync.py` | removed |
| `lib/sync-runtime.sh` | removed |
| `setup-sync.sh`, `setup-sync.ps1` | removed |
| `requirements-sync.txt` | removed |
| `docs/config-sync.md` | removed |
| `tests/test_config_sync.py`, `tests/config-sync.sh`, `tests/codex-config-sync.sh`, `tests/ai-config-sync.sh`, `tests/inspect_codex_hooks.py` | removed |
| `tests/fixtures/codex-config.toml`, `tests/fixtures/portable.rules` | removed |
| (new) | `lib/coding-agent-kit/config.py`, `install.sh`, `docs/configuration.md`, `tests/config.sh`, `tests/test_config.py`, `tests/contract.sh`, `tests/standalone-e2e.sh` |

Every other 0.1.0 path is unchanged: `.gitattributes`,
`.github/workflows/ci.yml`, `.gitignore`, `.gitleaks.toml`,
`.pre-commit-config.yaml`, `AGENTS.md`, `CHANGELOG.md`, `CLAUDE.md`,
`LICENSE`, `README.md`, `docs/account-launchers.md`, `docs/codex-as.md`,
`tests/COVERAGE.md`, `tests/account-enrollment.sh`,
`tests/claude-customizations.cjs`, `tests/codex-as.sh`,
`tests/fixtures/bash_aliases`, `tests/fixtures/claude-settings.json`,
`tests/fixtures/zsh_aliases`, `tests/run.ps1`, `tests/run.sh`,
`tests/test-entrypoints.sh`, `tests/test_account_enrollment.py`,
`tests/test_codex_as.py` and `tests/test_codex_sharing_native.py`.

## 0.1.0

- Extracted from dotfiles 6fe50bc, no behavior change. The `codex-as` and
  `claude-as` launchers, the AI config sync engine `lib/config_sync.py` and
  the Claude status line, notification and Git-hook helpers keep their
  dotfiles paths and bytes. The `*-sync` launchers, `lib/sync-runtime.sh`,
  `setup-sync.*` and `requirements-sync.txt` are reference twins of the
  dotfiles binding: byte-identical, except that the dotfiles
  `lib/sync-runtime.sh` and `setup-sync.*` name the engine inside the
  submodule. The imported history keeps the commits that touched these files.
- The moved suites read frozen copies of the dotfiles settings in
  `tests/fixtures/`; the tests of dotfiles content stay in dotfiles.
  `docs/config-sync.md` keeps the helper half of the dotfiles guide.
