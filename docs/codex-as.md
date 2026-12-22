# codex-as

See [account launchers](account-launchers.md) for daily use, first-time initialization, new-account login, and completion. Paths below use the configured `<codex_home>` (default `~/.codex`) and `<secrets_dir>` (default `~/.secrets`); see [configuration](configuration.md).

```sh
codex-as ayting
codex-as work resume --last
codex-as ayting exec --json "Check the tests"
```

For existing accounts, `codex-as` can [offer an update](#codex-updates)
before the session starts. For a new account it asks for confirmation,
runs native device login in an empty temporary `CODEX_HOME`, saves the
credentials and continues the original command. On a volume that ignores
case, as macOS's by default, a name that differs from a saved account only
in case is refused.

The launcher's [own options](account-launchers.md#own-options) include
offline account queries. `codex-as --list` (`-l`) prints account names,
`--labels` adds last-seen emails for zsh completion and `--info NAME`
(`-i NAME`) shows the last-seen email, plan and usage of one account.
`--show-config` identifies the configuration file, native executable,
`<codex_home>` and `<secrets_dir>`. These queries never start Codex or
open a credential.

## Codex updates

When a newer stable version is available, `codex-as work` can ask before
opening the session. The same prompt applies to interactive `resume` and
`fork`. Choose a number and press Enter.

| Choice | Effect |
| --- | --- |
| `1` | Run the configured `codex update` in the shared `<codex_home>`, then start the requested account with the installed CLI. |
| `2` or Enter | Skip once. The next eligible launch can ask again. |
| `3` | Skip this version for all accounts using the same release source. A newer release can prompt again. |

The updater runs from `/` before any session takeover, without account
arguments or `CODEX_SQLITE_HOME`. After the menu the launcher checks the
executable, configuration and account again. An ordinary update failure
prints a warning and continues if the CLI is still usable. An interruption
cancels the launch.

With automatic updates enabled, `codex update` of codex-cli 0.179.0 or newer
also updates Codex's managed background server. Restarting it may interrupt
active or queued work there. When only that step fails, Codex reports a failure
although the new CLI is installed, so the warning says that the update may have
been applied.

To turn off startup checks, set `check_for_update_on_startup = false` at
the top level of `<codex_home>/config.toml`. An opt-out in a selected
profile, project, system or managed file checked by the launcher also
wins. To update manually, use `codex-as work update`. It works without
opening that account. The kit's [own updates](install.md#managed-install)
are separate.

Checks require an existing account, a foreground terminal on all three
streams and a supported stable installation. As in Codex, the menu
discards partial input typed before the choices appear. An initial prompt such as
`codex-as work "review this"`, an unknown option, enrollment, `exec`,
`review`, queries and window operations skip the check. The launcher
recognizes a standalone command that follows the shared `current` link,
the macOS Homebrew cask and a standard global npm installation. A pinned
binary or a different package manager prefix on `PATH` skips the offer.
Your package manager's own settings still control where it installs.

The check reads public release metadata from GitHub for standalone and
npm installs. For npm it also checks that the registry has the release.
For Homebrew it uses the cask API. It sends no account credentials.
The lookup has a two-second deadline. The private cache under
`${XDG_STATE_HOME:-~/.local/state}/coding-agent-kit/updates/` is shared
across accounts per source. A successful check lasts 20 hours. Failed
lookups defer another attempt for five minutes. A busy lock, unavailable
cache or failed lookup lets the session start without a menu.

## Window starts

Use `codex-as --windows` for all window operations. The
[setup guide](account-launchers.md#starting-a-codex-usage-window) explains
how to select accounts and windows. The [command table](#scheduled-window-starts)
covers both manual checks and the optional Linux timer. Window commands
accept no native arguments or reserve overrides.

The source is the guard's private `codex-usage-NAME.json` for the ChatGPT
user and workspace, which includes readings from guarded sessions that
are still open. The command identifies five-hour and weekly windows by
duration (300 and 10080 minutes) in either slot. A window without a reset
timestamp cannot trigger a request. Its usage still counts toward its
reserve. A 100% reserve on either reported window always blocks the
request. The offline `--info` cache can include sessions without hooks and
cannot authorize a request.

Just before launch the kit checks the login and stored reading again.
It records the attempted reset times by login in `guard/codex-window-TAG.json`,
where `TAG` is the same user and workspace hash as in the guard's notes.
A short lock on a stable sibling `.lock` file serializes the read and
atomic replacement of the JSON file. Across aliases in the same state
directory, the kit allows one attempt per login, workspace, window length
and reset time. For that window, a reset within 120 seconds of the recorded
reset counts as the same one.

The guard stores usage readings separately for each name. A weekly-only
alias and a five-hour-only alias can each send a prompt even when both
windows reset at once. For each ChatGPT login and workspace, schedule only
one account name on one host. You can enable both windows under that name.
Hosts with separate state cannot coordinate. Another client can use the
account without updating this host's readings, so an extra request is
still possible.

An unattended check exits 1 if an account lock is busy before launch, or if
the setup lock that all accounts share stays busy for one second. No attempt
has been recorded yet, so a later invocation can try again. After
recording the attempt, the launcher rechecks the account link, login,
workspace and local hook marker before running Codex. A failed check leaves
the attempt recorded. Avoid changing the login during the command. The
native CLI opens its credentials separately, and the kit can only verify
that its prompt hook ran after the native command returns.

One attempt runs a fresh `codex exec` with a private empty working directory
in `guard/`, a read-only sandbox, low reasoning effort, closed stdin and a
fixed prompt asking for just `OK` without tools. It keeps the normal guard
hooks and session recording. Native startup hooks, configuration and retries
still apply. The kit submits one prompt. Codex controls how many HTTP requests
and tokens it uses. The version check has a 10-second timeout and the model
command has a 120-second timeout. A cancellation during the version check
stops the run even if a wrapper reports a successful version afterward.

Confirmation requires a successful guarded run and a fresh reading from
that launch's own turn for the original login. For each due window, the
reply and the guard's stored reading must both show a new future reset
and agree within 120 seconds. The native command can exit 0 even when
the guard refused the prompt.

## Window plan and change notifications

`codex-as --windows --json` reads enrollment metadata, configuration, guarded
readings and previous attempts once for the enabled names. It does not open
login files, wait for a reset, start Codex, change state or access the
network. It writes one JSON object on stdout. The version 1 schema uses
account names as keys, in sorted order. A plan with no enabled names has
an empty `accounts` object.

```json
{"version":1,"accounts":{"personal":{"state":"idle","next_at":null},"work":{"state":"waiting","next_at":1800000015}}}
```

`next_at` is an absolute Unix timestamp in seconds. The 15-second margin
is already included. An external scheduler should read a fresh plan and
invoke `codex-as --windows --now NAME` only when the state is `due`.

| State | Meaning of `next_at` |
| --- | --- |
| `waiting` | Earliest future target for this account. |
| `due` | The target has passed. The guarded launcher verifies eligibility again. |
| `blocked` | Next useful check after the limiting reserves clear, or `null` if their release is unknown, a reserve is 100%, or all remaining targets will be stale by then. |
| `idle` | `null`. No actionable reading, including stale and previously attempted resets. |
| `unavailable` | `null`. The name is configured but is missing from the enrollment list. |
| `error` | `null`. The account could not be planned safely. Check its policy and private state. |

A valid response exits 0 even if individual accounts are unavailable or
have errors. A command or configuration failure can prevent the entire
query and exits nonzero. The response contains no emails, tokens or
login hashes. Keep local labels and times private.

To subscribe on one host, the consumer creates an owned, real directory
with mode 0700 at
`${XDG_STATE_HOME:-$HOME/.local/state}/coding-agent-kit/guard/window-events`,
under a private guard directory. As for other kit state, a relative
`XDG_STATE_HOME` selects the default. A successful guarded usage write
can then create an empty 0600 `pending` file inside it. The marker covers
all accounts and is a request to recalculate. Other guard files are private
implementation details.

The kit signals a new, lost or recovered timed reading, a change in owner
or supported windows, any saved change to a reset, and a decrease in usage
that could release a reserve. An increase with unchanged timing needs no
wakeup. Events coalesce until the consumer removes `pending`. Notifications
are best effort. A service-side change is visible here only after a local
guarded session records it.

Watch for the presence of `pending`. Remove it **before** reading the plan
and check again for its presence after processing, so concurrent updates
survive. Replan on user startup, on changes to the window configuration,
after each attempt and at the earliest known time. Never immediately
rearm an unchanged, past-due failure. Preserve the other accounts' targets.
Removing the empty subscription directory stops notifications.

## Scheduled window starts

Use [one configuration file](configuration.md#codex-window-starts) for all
accounts. The enabled `[window_start.NAME]` entries select the accounts and
windows for both manual and scheduled checks. No command in the installer
enables delivery. Use only one scheduler and one host per login and workspace.

| Command | Behavior |
| --- | --- |
| `codex-as --windows [NAME]` | Preview one name or all enabled accounts offline. |
| `codex-as --windows --json` | Print the [versioned offline plan](#window-plan-and-change-notifications) for all enabled accounts. |
| `codex-as --windows --plan` | Print the earliest target in UTC or `No known target` offline. |
| `codex-as --windows --now [NAME]` | Check one name or all enabled accounts now. Each due, eligible account can spend quota. |
| `codex-as --windows --enable` | Enable systemd delivery. A due account can spend quota immediately. |
| `codex-as --windows --status` | Check whether the watch is active and compare the loaded timer to its saved date. |
| `codex-as --windows --disable` | Stop delivery without changing the account policy, usage or attempt history. |

Only the last three commands require systemd. `--plan` calculates a target
even on a host where scheduling is disabled. Use `--status` to inspect
the actual schedule.

An early `--now` returns without waiting for a reset. Manual and scheduled
batches use one local snapshot and run `codex-as --windows --now NAME`
in parallel for due accounts. Each child checks the current login,
reserves and attempt record again. The batch reads back the deadlines
after attempts. An account failure can produce a nonzero exit alongside
useful results for other names. A start still due after a failed launch
waits for another event. The kit keeps a recorded attempt even when it
cannot confirm the reply.

### Linux setup

Use a Linux user session with systemd 248 or newer, the installed
`~/.local/bin/codex-as`, `~/.config/coding-agent-kit/config.toml` and
the default state under `~/.local/state`. The units follow the installed
link through updates. Their PATH is `~/.local/bin`, `/usr/local/bin`,
`/usr/bin` and `/bin`, where Python 3.11+, Codex and the interpreter of an
npm-installed Codex must be found. `--enable` runs `codex --version` through
the installed launcher with that PATH and refuses when it fails. Link what
is missing into `~/.local/bin`, or configure an absolute Codex executable.
First run a [guarded session](account-launchers.md#starting-a-codex-usage-window)
so there is a trusted reading. Stop any external scheduler before enabling.

`--enable` writes user units in `~/.config/systemd/user` and enables
`coding-agent-kit-codex-windows.path`. The directories must be real and
yours, under the same [group rule](configuration.md#file-permissions) as
the configuration file's.
At user manager startup the watch requests a fresh check. Check `--status`
after the initial check finishes. Use
`journalctl --user -u coding-agent-kit-codex-windows.service` for failures,
with the reason of each failed start. Rerun `--enable` to request another
decision.

The manager holds a single absolute `OnCalendar` date with `AccuracySec=1s`
in `$XDG_RUNTIME_DIR/systemd/user/coding-agent-kit-codex-alarm.timer.d/next.conf`.
The target already includes the 15-second margin. With no known date the
timer watches only for clock changes. A configuration change or a timer
event creates the same marker as a changed reading. The watch consumes
the marker before planning so another change during a request survives.
There is no periodic polling or resident kit process.

After a failed initial query with no future deadline, one recovery check
runs 90 seconds later. A timer reload, restart or verification failure
gets one retry after one second. This retry touches only the timer.
If both tries fail the service reports the error and keeps the intended
date for diagnosis. Check `--status` and the journal before intervening.

The [timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)
does not wake sleeping hardware. It catches up on resume. With no running
user manager, the next initial check runs when that manager starts.
[Lingering](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html)
lets the user's services run after logout and start at boot. It is a
separate host setting affecting all of the user's services.

## Daemon takeover

```sh
codex-as work resume SESSION_UUID
codex-as work resume
```

Ordinary `codex resume` can reuse a root daemon's loaded session. An account
launch uses an independent backend to keep authentication fixed, so the root
daemon must release a session before the account can write it; otherwise native
Codex shows "This conversation is open in another app". Before an interactive
resume starts, the launcher releases such sessions through native
archive/unarchive:

- An explicit `resume UUID` held by the root daemon is taken over without a
  prompt when the session and its loaded spawned agents, archived ones
  included, report `idle` (or `systemError`). When any of them may be running
  (an active turn, any other status, or a backend that reports none), the
  launcher asks first. The status is a snapshot: a turn that starts just before
  the archive is still ended.
- `resume --last` opens one session: the most recently updated one native
  Codex lists (the state database first, then a scan) whose rollout file
  exists, a top-level `cli` or `vscode` session of the launch directory
  (`-C`/`--cd` included); any directory with `--all`, and `exec` and
  `appServer` sessions too with `--include-non-interactive`. The launcher looks
  that session up in the root daemon's `thread/list` and takes over only that
  one, when the daemon holds it and it is idle; if it may be running it stays
  and is named, and native Codex opens it into its conflict screen.
- The picker selects inside native Codex, which reports the choice nowhere
  outside its process, so the launcher cannot wait for it. Before it starts, it
  takes over the idle top-level sessions the root daemon holds that the picker
  lists by default: the same directory and source rules, a first message
  (native lists no empty session) and not ephemeral. It names them on stderr,
  including ones not selected afterwards. Native unarchive refreshes their modification time, so
  they move to the top of the picker. Sessions that may be running are left
  alone and named; selecting one shows the native conflict screen, and
  `codex-as NAME resume UUID` asks before ending it. Spawned agents follow their
  parent. A daemon-held session from another directory, reached by switching
  the picker to the repository's other checkouts or to all sessions, also shows
  the conflict screen; R cannot help there, so quit and rerun with `--all` or
  `codex-as NAME resume UUID`.
- For a ChatGPT login, `--last` and the picker leave out the sessions that
  another user or workspace created, also with `--all`, and the launcher leaves
  those in the root daemon. Sessions recorded before Codex 0.168.0 carry no
  such mark and are listed for every login, and an API key login sees them all.
  `resume UUID` continues a session of any login.
- These are the rules of Codex 0.168.0 and newer. Clients before 0.168.0 list
  the sessions of every login, before 0.167.0 only those of their own model
  provider, and before 0.165.0 also those of the same place in linked Git
  worktrees. With them `--last` can close an idle session that it does not
  open, and a listed session that stays in the root daemon shows the conflict
  screen; `resume UUID` avoids both.
- A resume command with an option the launcher does not know takes nothing over
  and says so: clap rejects a typo such as `--lats` only after the launch. Its
  operand may then be that option's value, so a session name is not refused.
- A session held by any other process, such as another terminal or an IDE
  extension's own backend, is never touched; native Codex shows its conflict
  screen. Help, exec and fork never take over. A daemon-held session that is
  already archived is refused; unarchive it in the original client first.

Takeover ends the selected session and its spawned descendants in the root
daemon, so every client attached to it closes that session: Desktop, or a plain
`codex` TUI that attached to the daemon. Native archive/unarchive temporarily
changes their saved visibility. The launcher restores visible descendants and
keeps already archived descendants archived before starting the account backend.
Other daemon sessions remain loaded. SessionEnd hooks run, and the session's
modification time becomes the takeover time; runtime execution and hook effects
cannot be rolled back. The session UUID
and saved history remain available. Native writer locks still prevent a second
writer if shutdown is delayed or another client resumes the thread concurrently,
for example a Desktop that reopens the session right after the unarchive. After
five seconds `resume UUID` then stops and asks for a retry, which takes a
reopened session over again; the picker and `--last` warn and launch, and native
Codex shows its conflict screen. The lock probe briefly holds a free writer
lock, so a native client opening it at that instant also sees the conflict screen.

Before archive, a 0600 recovery journal is written and synced, including its
directory, under `<codex_home>/accounts/.locks/UUID.handoff.json`; a per-UUID lease
next to it serializes takeovers and is removed when one ends. A timeout,
disconnect or interruption with unknown archive completion retains the journal.
The next `resume`, `fork` or `exec resume` of that UUID, or the next picker or
`--last` launch whatever its directory, finishes the recovery without a prompt.
Recovery only restores saved visibility: `resume UUID` then takes that session
over as usual, and the picker and `--last` take it over only by their own
rules; fork and exec resume never take over. A journal that does not parse was torn
before its archive started, so it is removed, even without a running daemon.
Root unarchive serializes behind any preceding native archive before descendant
visibility is restored. An explicit UUID does not launch the account backend
while that session's recovery remains incomplete, because native Codex would
open it archived. `--last` also stops when its own takeover ends that way; the
same command then finishes the recovery and opens that session. If the recovery
fails again or the daemon is not running, that retry only warns and launches, as
the picker does, and native Codex may open another session; `resume UUID` keeps
to the right one. The messages point to the preserved records in
`<codex_home>/accounts/.locks`. `--last` chooses its session after recovering
the others, since a restored session becomes the newest. Keep the journal until
the helper removes it. Declining the confirmation leaves session state untouched.

This flow accepts root daemons at 0.161.0 or newer; it needs a controlling
terminal only to confirm a session that may be running. It verifies the private
Unix socket and returned home/version without starting or stopping a daemon. A
daemon that fails these checks is not used, and native Codex shows its conflict
screen. Without a running daemon the picker and `--last` print nothing unless
recovery records are preserved; an explicit UUID held by another process warns
and launches.

## Version compatibility

There is no version allowlist. The launcher accepts `codex-cli 0.161.0` or newer,
for a launch with a [usage reserve](#usage-reserves) as for any other,
including prereleases of later versions (a prerelease precedes its release, so
`0.161.0-alpha.1` is refused), and refuses version output it cannot parse.
0.161.0 is the oldest release with a recorded pass of the native suite below. In
the recorded runs of older releases, 0.160.1 and 0.158.0 fail its daemon
takeover fixture, and 0.155.1 also fails the refresh writeback test and lacks
`--no-daemon`. The launcher relies on these runtime rules instead:

- Arguments are forwarded unchanged after the launcher's own
  `-c cli_auth_credentials_store="file"` and `-c sqlite_home=...`; every command
  but `exec` also gets `-c check_for_update_on_startup=false` and `--no-daemon`
  (not repeated when the caller gives a root `--no-daemon`, which clap allows
  once). A launch with a [usage reserve](#usage-reserves) adds the guard's two
  hooks and turns goals off, and Codex Cloud in the TUI, before the caller's
  arguments. Subcommands and options added by later releases pass through; the
  launcher never parses `codex --help`.
- A help or version flag before any subcommand or prompt (`NAME --help`,
  `NAME -V`), `help`, `update` and `completion` are the same for every login,
  so they run as plain `codex` with the root `CODEX_HOME`, no added flags and no
  environment or configuration checks; the argument refusals below still apply
  first, so `codex-as NAME -c chatgpt_base_url=URL --help` is refused. A help flag later in the
  command line may belong to a program Codex runs, so it uses the account as
  usual. Account sessions disable the native startup check because the
  account's `CODEX_HOME` differs from the shared installation root.
  The [launcher prompt](#codex-updates) keeps updates in the shared home.
- Refused: `login` and `logout`, which revoke the account's tokens (`login
  status` and their `--help` pass), and `app-server --startup-sign-out`,
  which signs the account out and revokes its tokens as `logout` does;
  `agents`, `queue`, `app` (a subcommand only on macOS and Windows;
  elsewhere a prompt word), any `remote-control` subcommand and
  `app-server daemon`, which need or start a daemon in the account home
  (foreground `remote-control` and other `app-server` modes pass, and so
  does `daemon` as a schema generator's word, as in
  `app-server generate-ts --out daemon`); `--remote`,
  `--remote-auth-token-env`, `--oss` and `--local-provider`; and `--cloud`
  with the TUI, `exec`, `resume` or `fork`, which Codex does not take with the
  `sqlite_home` that the launcher sets. Settings are
  checked by exact key: in `-c`, user and
  system configuration and the `-p` profile file, `model_provider` other than
  `openai`, endpoint or credential keys of `model_providers.openai`,
  `chatgpt_base_url` and `openai_base_url`; everywhere, project configuration
  included, `forced_login_method`, `forced_chatgpt_workspace_id` and the
  feature `use_agent_identity` (also through `--enable` and `features
  enable`). Native drops the provider and endpoint keys from project
  configuration, so they pass there. A refusal because of one of these
  settings in a file, or of a file that cannot be read, names the file. The
  `.codex/config.toml` of the launch directory or a directory above it that
  permissions deny you, as in another user's private `.codex`, counts as
  absent, because Codex cannot load it either. `-c` cannot set
  `cli_auth_credentials_store`, `sqlite_home` or
  `check_for_update_on_startup`, which the launcher sets itself, and a `-c`
  table or array is refused when it uses TOML 1.1 syntax (such as a trailing
  comma in an inline table) that this Python's `tomllib` cannot read.
- `-p NAME` and `--profile NAME` select profile v2, which layers
  `<codex_home>/NAME.config.toml`: the launcher links that file into the account
  home, where native Codex reads it, and checks it like the user
  configuration (absolute paths, the shared `sqlite_home`). A legacy
  `profile` key is a native error, and `[profiles.*]` tables are never
  applied, so neither is checked. `mcp login` and `mcp logout` authenticate MCP
  servers and pass through. Words after a known subcommand are its own (a
  sandboxed command line, a review branch, a prompt), so they are never read
  as subcommands; before one, a root prompt does not end clap's subcommand
  recognition, so `codex-as NAME hello logout` is refused.
- Also refused, by name with values hidden: environment variables that native
  Codex reads as a login, token endpoint or billing scope (`CODEX_API_KEY`,
  `CODEX_ACCESS_TOKEN`, `OPENAI_API_KEY`, which realtime voice uses as its
  login, `OPENAI_ORGANIZATION`, `OPENAI_PROJECT`, the token and login URL
  overrides and the workload identity variables); a `CODEX_HOME` other than `<codex_home>` or
  an initialized account home in `<codex_home>/accounts`; a `CODEX_SQLITE_HOME` or project `sqlite_home` other
  than the shared one; path fields in shared configuration that are not
  absolute, `~/` included; and an administrator
  `cli_auth_credentials_store` other than `file`. Variables no
  supported release reads as Codex's own login, such as `OPENAI_ORG_ID`, pass,
  and so does `OPENAI_BASE_URL`, which only routes the user's own API key for
  programs Codex runs.
- A future subcommand that changes authentication would also pass through; the
  exit repair described in [account launchers](account-launchers.md) detects a
  removed or replaced link, but a server-side revocation cannot be undone.
- That exit repair still detects an auth link replaced by a regular file and
  imports it only when the identity matches and secrets are unchanged. Either way
  the launcher warns, because the tested releases write through the link.
- Session deletion does not write through the index link: codex-cli 0.174.0
  `codex delete`, `/delete` and `thread/delete` rename a filtered copy over
  `CODEX_HOME/session_index.jsonl` under an flock of
  `session_index.jsonl.lock` beside it. The exit and startup repair in
  [account launchers](account-launchers.md) merges that copy back under the
  same locks (`test_codex_sharing_native.py` pins it with the installed Codex).
- Takeover accepts any backend version at or above the minimum; a protocol or
  semantic mismatch stops it, and once its journal is written that journal is
  kept until a later run recovers.

After `codex update`, run `tests/codex-as.sh`; it uses the `codex` on PATH, or
`CODEX_NATIVE_BINARY`. For usage reserves also run `tests/codex-guard.sh`,
whose `RealCodex` cases check the guard's hook contract offline against the
`codex` on PATH only. Recorded passing runs of `tests/codex-as.sh`, by the kit
release whose code and suite ran:

| Kit | Codex releases | Takeover daemon / client |
| --- | --- | --- |
| 0.7.7 | 0.167.2 | not run |
| 0.7.5 | 0.163.0, 0.166.0, 0.167.0 | 0.163.0 / 0.167.0, 0.167.0 / 0.163.0 |
| 0.1.0 | 0.161.0, 0.162.1, 0.163.0 | 0.161.0 / 0.163.0, 0.162.1 / 0.163.0, 0.163.0 / 0.161.0 |

A root daemon at 0.166.0 or newer needs kit 0.7.5 or newer. A takeover that an
older kit left pending completes when the same command runs again with the
current kit.

## Usage reserves

[Account launchers](account-launchers.md#usage-reserves) describe what the
reserve guard does, its messages, the launch forms and refusals, the trust
step and the check after a run. These are the Codex details.

A launch with a reserve on passes these values after the launcher's own `-c`
values (and `--no-daemon`, for every command but `exec`), before the caller's
arguments:

```text
-c 'hooks.UserPromptSubmit=[{hooks=[{type="command",command="\"$CODING_AGENT_KIT_GUARD_PYTHON\" -I -B -S \"$CODING_AGENT_KIT_GUARD_SCRIPT\" prompt",timeout=20}]}]'
-c 'hooks.PreToolUse=[{hooks=[{type="command",command="\"$CODING_AGENT_KIT_GUARD_PYTHON\" -I -B -S \"$CODING_AGENT_KIT_GUARD_SCRIPT\" tool",timeout=20}]}]'
-c features.goals=false --disable goals
-c features.tui_multi_backend=false   # the TUI, resume and fork with codex-cli 0.165.0 or newer
```

- The tool hook has no matcher, so it sees every tool that reaches Codex's
  `PreToolUse`, namespaced tools and calls nested in code mode included.
- The hook's shell takes both paths from the environment that codex-as
  exports: `CODING_AGENT_KIT_GUARD_PYTHON` is the launcher's own interpreter,
  so another `python3` on the hook's `PATH` cannot make the hook fail, and
  `CODING_AGENT_KIT_GUARD_SCRIPT` is `guard.py`, in a managed install through
  its `current` link, so a session that outlives a kit update still finds a
  guard. With `CODING_AGENT_KIT_GUARD`, which holds the launch (the account,
  the reserves, the start time, the paths of the account's record, of the
  launch's state and of the marker below), they are the launcher's channel to
  its guard, no interface for other programs; every codex-as launch first
  removes inherited ones. Of a hook event the guard reads two fields,
  `transcript_path` and `turn_id`. The path of the account's record stays in
  the launch and the Codex guard does not read it.
- The two hook values are the same on every launch, account, host and kit
  release, because Codex trusts a hook by a hash of its definition. "Trust all"
  in "Hooks need review" writes these records into the shared
  `<codex_home>/config.toml`, through the account home's link, which stays a
  link; codex-cli 0.161.0 through 0.169.0 compute the same keys and hashes:

  ```toml
  [hooks.state."/<session-flags>/config.toml:user_prompt_submit:0:0"]
  trusted_hash = "sha256:c80a71faf46fb72216d9c2f64df47b9d71695077111da55efa23e7add88d05b6"

  [hooks.state."/<session-flags>/config.toml:pre_tool_use:0:0"]
  trusted_hash = "sha256:3171e9d47605b7a9d46f6bbd57941f1de4cbec6880ccf75955321f963ed35733"
  ```

  A hook that another program passes on Codex's command line for the same
  event, as its first group and first handler, has the same key and another
  hash, so the two replace each other's trust. `enabled` set to anything but
  true under one of these keys turns that hook off; a guarded launch refuses
  that in the shared `config.toml` and in the selected profile's files.
- The marker that lets headless launches run is `codex-hooks-90aeb3ec484a2ca6`
  in the guard directory beside the account metadata, named by the first 16
  hex digits of the SHA-256 of the two hook values. The guard creates it at a
  tool call, and the warning after a run removes it.
- Goals: native Codex applies `--disable` after every `-c` value and
  `--enable`, but a `--disable` after a subcommand replaces clap's list, so the
  `-c` value has to hold on its own; a caller's `--enable goals` and a `-c`
  value that could turn goals on are refused. In codex-cli 0.161.0 through
  0.169.0 `goals` is a stable feature and `--disable goals` is accepted
  without a warning.
- Codex Cloud: with `tui_multi_backend`, on by default from codex-cli 0.178.0,
  the TUI can start or continue a conversation in Codex Cloud, where no hook of
  the command line runs, and saves that choice for later sessions. The key
  exists from 0.165.0; an older Codex warns about an unknown key, and refuses
  it with `--strict-config`, so it does not get the value.
- The hooks feature is checked off in every configuration file that Codex may
  load for the launch: `<codex_home>/config.toml`, the selected profile's
  `<codex_home>/NAME.config.toml` (and the account home's own file of that
  name where it is not a link to it), `/etc/codex/config.toml`,
  `/etc/codex/managed_config.toml`, `/etc/codex/requirements.toml`, and the
  `.codex/config.toml` of the launch directory and of every directory above
  it, as given and resolved, whatever Codex's trust of that project. A goal
  setting other than false counts in the managed files only
  (`/etc/codex/managed_config.toml`, `/etc/codex/requirements.toml`), which
  Codex applies over the command line. Cloud requirements, which only Codex
  fetches, and a requirement that allows managed hooks only are not read:
  under either Codex runs none of the guard's hooks, which the check after the
  run reports.
- The guard reads at most the last 1 MiB of the rollout that the event's
  `transcript_path` names, and of it the lines of the launch's turns in that
  rollout: the event's own turn and the turns whose `turn_id` an earlier hook
  event of this launch carried with this rollout's path, which the launch's
  `turns` file in the guard directory keeps. The guard adds a turn there at
  the turn's first event in a rollout while the file holds less than 1 MiB;
  a turn that it could not add (a full disk) counts at that turn's own
  events only, and at a later turn's event or after the run it is none of
  the launch's turns. Once the file holds 1 MiB, an event whose turn is not
  in it is read by time (below). A line belongs to the turn that the last
  `task_started`, `turn_context` or `token_usage_record` line up to it names,
  until a `task_complete` or `turn_aborted` line ends that turn; only an id in
  UUID form names a turn, and an `item_completed` line, which can follow its
  turn's end, names none. Lines a sub-agent inherited from its parent never
  count, and the turn lines that Codex copies into a sub-agent's rollout name
  the parent's turns, which are the launch's in the parent's rollout only. A
  snapshot is the newest `token_count` line of those turns with at least one
  usable window (a finite percentage of 0 or more, above 100 counting as 100)
  that a model response of its turn precedes; it carries the time, to the
  second, of the turn's last `token_usage_record` line before it (its own
  time when the turn has none), and its limit family is its own `limit_id`,
  `codex` being the general one. A snapshot of the general family takes from
  the account's attested usage the windows it does not name, and is recorded
  there; one of another family stands alone, as the limit the session's
  requests count against, and is never recorded. A line longer than the
  part read, such as a tool output of more than 1 MiB, can leave a turn's
  newest token count before the first line of the tail that names a turn.
  When the tail starts within the file, its first naming line names one of
  the launch's turns and is no `task_started`, and no `task_started`,
  `task_complete` or `turn_aborted` line stands before that line, the
  newest token count before it with a usable window and a readable time is
  read as that turn's: while the launch's turns hold no snapshot, the guard
  decides on that reading as on a snapshot, but it is never recorded,
  neither in the attested usage nor after the run. While the launch's turns
  hold no snapshot that names a window of a known length, nor such a
  reading, a token count without a usable window in them makes the session
  blind unless it is a compaction's (at a prompt, a model response in them
  does too); a model
  response is a reasoning item, an assistant message, a `_call` item or a
  `token_usage_record` line. A format change fails closed: a snapshot that
  names no window of a known length counts as none, and a token count whose
  time cannot be read counts as one without rate limits, as does, where the
  guard reads by time, a model response whose time cannot be read. The guard
  reads by time instead, the lines stamped from 5 seconds before the launch
  started, each snapshot with its own line's time and no model response
  needed before it, and records nothing, when the launch has no `turns` file
  or one it cannot read (coding-agent-kit 0.9.0 or 0.9.1 started the launch),
  when the event carries no turn id in UUID form or a path that is no rollout
  below `sessions/`, when the `turns` file holds 1 MiB and the event's turn
  is not in it, when the tail names no turn at all, and at a tool call
  whose turn is not among the turns the tail names. A prompt whose turn the
  tail does not name, while it names others, is judged by the launch's
  earlier turns there and the attested usage. When the rollout cannot be
  read, the guard uses the account's attested usage, and the session is never
  blind.
- The account's attested usage is `codex-usage-NAME.json` in the guard
  directory, a 0600 file replaced atomically: `owner`, `usage` in the shape
  of the account record's, and the `rollout` and `launch` the reading came
  from. The guard writes it at an event whose view holds a general-family
  snapshot of the launch's own turns, and codex-as after a run from the turns
  its hooks named, when the login after the run is the one the launch started
  with. A short lock on `codex-usage-NAME.lock` serializes the read, merge
  and replacement. A writer waiting more than half a second skips that
  save. The newest saved `seen_at` wins. A window omitted by the newest
  snapshot stays while its reset lies ahead. For 300 seconds, equal usage
  with at most five seconds of reset jitter relative to the last saved
  reading can skip a write if planning validity is unchanged. A larger
  correction or recovered reading bypasses this limit. The 120-second
  tolerance applies only to attempts and confirmations.
  A reading stamped more than 5 seconds ahead of this
  host's clock is never stored, and one stored that way gives way to the next
  reading. `owner` is the first 16 hex digits of the SHA-256 of the login's
  ChatGPT user and workspace: a launch reads the file only when it names the
  launch's login, or whatever it names when the launch has no readable
  `turns` file, and a write replaces another login's reading. Nothing else writes it, a launch
  without a reserve never opens it, and removing it is always safe, though
  a session of the account that still holds the old reading in its own
  turns writes that reading back at its next prompt or tool call, so such
  sessions are closed, or relaunched with that window's reserve off, first
  ([account launchers](account-launchers.md#what-it-does-not-stop)).
- After Codex exits, codex-as reads the last 1 MiB of each rollout that the
  launch's `turns` file names, at most 64 of them, the newest file time
  first, and in each the turns noted for it, as the guard reads them. When
  that part of one of these rollouts names a turn, noted or not, the record
  that `--info` shows takes from each rollout the newest snapshot of its
  noted turns, when that snapshot is of the general family, and of these
  the newest, whoever created the thread, and nothing else: in that part a
  turn of another client in the same thread never counts. When the noted
  turns give no such snapshot there, the record keeps its stored usage.
  When no such part names a turn (hook events without a turn id in UUID
  form, rollouts without turn ids in that form, rollouts that are gone) and
  the guard ran at a prompt or a tool call of the launch, codex-as reads
  the run by creator and time, as it reads a launch without a reserve
  ([account launchers](account-launchers.md#account-metadata)), and writes
  no attested usage; when the guard ran at neither, the record keeps its
  stored usage.
- After a headless run (`exec`, `review`), codex-as prints the guard's latest
  refusal of that run on stderr, since `codex exec` exits 0 after a refused
  prompt or tool call and, for a refused prompt, shows no reason (for a
  refused tool call Codex logs the reason on stderr, and the model reports
  it).

### Which sessions are the run's own

After Codex exits, codex-as reads the rollouts under `<codex_home>/sessions`
whose file time is at most 300 seconds before the run began (on a network home
directory the file times come from the server's clock): at most 1024
`session_meta` lines, those of the sessions it resumed by id first, then the
oldest start first. It keeps the sessions of this account's ChatGPT user and
workspace, as Codex records each session's creator, and groups each sub-agent with its parent; guardian reviews run no
user hook and never count. The evidence is in the rollout lines stamped during
the run: a model request is a line of a model response or a usable rate-limit
snapshot, and a tool call one that the tool hook sees. Of a code-mode `exec`
only the calls nested in its script reach the hook, so it counts when the
script names `tools`, the object that makes them. No hook runs for `/compact`,
so the model responses of a session count for nothing when the run compacted
it and wrote no user message there. A `/compact` that is interrupted or fails
leaves no such trace and gives the warning when the run made no other request.

- The run's own, which give the warning and remove the marker: the sessions
  it resumed by id (a fork's source is not one); for a headless run, the exec sessions started in
  its directory during the run and, for `exec resume` without an id, the
  older sessions in which it began a turn in its directory (with `--all`, in
  any directory: the turn it begins in another directory's session records
  that session's directory with codex-cli 0.173.0 and 0.174.0), where several
  (other headless runs of the account) count only for what all of them show;
  and for an interactive run that is alone, the sessions it started in its
  directory or in a worktree that Codex manages under
  `<codex_home>/worktrees`, a `fork`'s new session, the sessions its `/cd` forks moved to, and every older session
  of the account written during it.
- Perhaps another client's, which give the notice and keep the marker: a new
  interactive session of the account in another directory that does not come
  from the run's own, also for a run that is alone; any session an
  interactive run wrote when it was not alone; during `exec resume --last`
  whose own session is not found, an older session written without a turn;
  and the sessions started in the directory of a headless run when only some
  of them show it.

An interactive run is alone when no other codex-as launch of the account held
the lease at its start or at its end and none arrived during it. Every launch
that can write sessions, with reserves or without, appends one byte to the
lease file `<codex_home>/accounts/.locks/NAME.lock`, so a launch that starts
and ends during the run shows too; a launch that holds the lease alone empties
the file once it reaches 4096 bytes. A client that takes no codex-as lease
(plain `codex` in the root home or started with the account's `CODEX_HOME`,
the desktop app or an IDE extension, logged in as the same ChatGPT user and
workspace) is not seen this way: an older session of the account that it
continues during an interactive run that is otherwise alone, or a TUI session
it starts in the run's directory, counts as the run's own, so its tool calls
there give that run the warning when the run made none. `--worktree` is refused with a
reserve on because Codex creates that worktree under its home, whose project
configuration the launch checks do not read and where the check after a
headless run does not look for its session; the TUI's own `/worktree` is
followed.

## Remaining differences from native Codex

`codex-as NAME ARGS...` aims to behave like logging in natively as NAME and
running `codex ARGS...`. What still differs:

- The refusals above and a [shared update prompt](#codex-updates) before
  the account session starts.
- With a usage reserve on, the guard's hooks, goals and, in the TUI, Codex
  Cloud turned off, and the refusals of
  [usage reserves](account-launchers.md#codex-as-with-a-reserve).
- Account launches never use a daemon, so `queue` and `agents`, which need
  one, are refused. Commands that act on a session the root daemon holds, such
  as `archive`, `delete` or `unarchive`, act through a separate backend, so for
  a held session they meet its writer lock instead of reaching the running
  session. Only interactive resume takes sessions over.
- Taking a session over closes it in the root daemon and in Desktop, and moves
  it to the top of session lists.
- Session names are refused for resume, fork and exec resume; use a UUID,
  `--last` or the picker. Native name lookup filters by the account's path.
- Tools that Codex runs see `CODEX_HOME` and `CODEX_SQLITE_HOME` of the account
  view, which codex-as must set, so a nested plain `codex` uses that account.
- While native Codex runs, a SIGINT sent to the launcher alone is ignored: a
  terminal's Ctrl-C reaches native Codex directly, and forwarding would deliver
  it twice. Send it to the process group instead. Before native Codex starts,
  Ctrl-C cancels the launch. SIGTERM, SIGHUP and SIGQUIT are forwarded; one that
  arrives after native Codex exited takes effect once the exit repair is done. A
  signal that the caller ignores, as `nohup` does with SIGHUP, stays ignored and
  is not forwarded. When native Codex dies of SIGINT, SIGTERM, SIGHUP, SIGQUIT,
  SIGKILL or SIGPIPE, the launcher dies of the same signal; other signals exit
  with 128 plus the signal number.
- Codex's own hint at exit, `To continue this session, run: codex resume ID`,
  names plain `codex`; continue the session with `codex-as NAME resume ID`.
- Two TUI actions need plain `codex`; every account shares their result.
  `/import` from an account writes the skills and commands it takes from Claude
  Code to `<codex_home>/accounts/.agents/skills`, where Codex does not look, and
  still reports success. Resetting the memories (`/memories`) fails, because
  Codex refuses the account's `memories` link.
- A logout inside Codex (`/logout`) is native and revokes the account's tokens
  in `<secrets_dir>/codex-NAME.json`; the launcher cannot stop it, and warns at
  exit with the steps to log in again. A write through the link that names
  another ChatGPT user is kept and reported.

## Symlink writeback verification

The source audit below starts from `codex-cli 0.162.1`, official tag `rust-v0.162.1` and commit `092d3acd6bec3e3a14bdc7e7a2810ab628ab759d`; the bullets name the later releases that change it. In `rust-v0.163.0`, `login/src/auth/manager.rs` and `login/src/auth/storage.rs` are unchanged; the native refresh test checks the behavior for every release it runs against.

- [storage.rs](https://github.com/openai/codex/blob/092d3acd6bec3e3a14bdc7e7a2810ab628ab759d/codex-rs/login/src/auth/storage.rs#L214) opens auth.json with OpenOptions write/truncate/create, then writes and flushes. This path uses neither rename/atomic replacement nor O_NOFOLLOW, so it follows symlinks to update the target.
- AuthManager saves refreshes through this storage.save. Imports and backups preserve all original bytes; Codex manages the actual refresh format. The wrapper does not implement OAuth refresh.
- From 0.167.0 ([#58251](https://github.com/openai/codex/commit/582a8812e0)) the save is atomic instead. It resolves the link chain to the target, writes a private (0600) `.auth-*` temporary file in the target's directory and renames it over the target. The link is kept and the secret's inode changes. It stays an owned 0600 regular file with one link, which is all the launcher checks. A file that is read-only or hard-linked is refused rather than split. Since 0.166.0 a commit holds `auth.lock` in the account home. Since 0.167.0 it also holds `codex-NAME.json.lock`, a lock file that stays beside the secret, and it saves a refresh only while the stored credentials are unchanged. Neither lock name matches `codex-NAME.json`, so neither is listed as an account.
- Each account's link stays fixed in its own home, and the root `auth.json` is never read or changed. Account repair leases do not serialize native cross-process OAuth refresh. Before 0.167.0 the native refresh semaphore is in-process only and file saves use truncate/write; newer releases serialize their own commits through the locks above. Native multiple-client behavior and its limitations remain.
- Native `thread-writer-locks` take cross-process exclusive locks by UUID. This directory and `.tmp/rollout-maintenance.lock` are shared. Compaction scheduling markers using create-new/unlink remain separate for each account; the shared lock still serializes maintenance.
- New threads are paginated by default, with actual history in `thread_history_1.sqlite`; the complete SQLite home must therefore be shared. Sharing only sessions JSONL is insufficient. The wrapper fixes the explicit database directory override while preserving an existing absolute `sqlite_home`.
- Native configuration editing resolves the symlink writeback path, so config/value/write preserves the shared config link. Relative paths read from configuration instead resolve against the account home, so the wrapper rejects relative path fields in shared user configuration.
- Session-name lookup uses lexical prefix filtering by account path; cross-account resume and fork go by UUID, since from 0.168.0 `--last` and the picker [can leave out another login's sessions](#daemon-takeover). Native remote plugin sync removes bundles not installed by the current account, so remote caches are isolated.
- The CLI supports a one-time `-c 'cli_auth_credentials_store="file"'` override. Every command but exec adds `--no-daemon` to avoid reusing stale authentication in a persistent app-server; exec remains a separate invocation.
- Native login clears existing authentication and may revoke it. Login therefore runs only in a temporary home without old credentials, never through logout/login in the shared home.
- Native subcommands can still appear after the root command's prompt; the wrapper also rejects login and logout in those positions. Prompts, option values and words after a known subcommand are preserved.
- Complete credentials are checked against the native JSON format before switching: NaN/Infinity, invalid non-null tokens, and any supplied but invalid last_refresh are rejected.

Static verification is combined with real offline app-server tests of each tested release. Fictitious fixtures verify legacy/paginated history resume across homes, SQLite list order, concurrent different UUIDs within/across accounts, rejection/release of writes to the same UUID, and shared config editing. There are no login or turn/start requests, and no HTTP requests besides the local token endpoint of the refresh test. `thread/list` checks discovery and ordering without directly operating the terminal picker/`--last`. A native refresh test sends `getAuthStatus` with `refreshToken` to a local token endpoint (`CODEX_REFRESH_TOKEN_URL_OVERRIDE`) and checks four things: the rotated tokens land in the linked secret (in place before 0.167.0, by atomic replacement since), the account link is intact, the secret is still an owned 0600 file with one link, and no credential copy is left beside either one, apart from the native lock files. Fake Codex atomic replacement tests prove only wrapper logic; real-account authorization, quotas and server-side token lifetimes remain unverified.

Takeover also relies on these native protocol semantics: `thread/unsubscribe` only removes
the requesting client's subscription; `thread/archive` ends the selected runtime
and spawned subtree; `thread/unarchive` restores one saved thread before 0.166.0.
Since 0.166.0 ([#57635](https://github.com/openai/codex/commit/6ba3a84680)) it also
restores the thread's archived spawned descendants, even one archived on its own.
Restore therefore works the same under either behavior. After unarchiving the
session, it re-reads the subtree before each request and archives or unarchives each
spawned agent whose state differs from the journal. It repeats until the subtree
matches; the spawn depth bounds the passes. It never archives an agent that the
root daemon has loaded, together with any of its agents. A stale record must not
end running work, so that agent stays visible and the launcher warns. Native delete
removes a thread together with its spawned subtree. A saved agent that has left the
session's subtree and passes the deletion test below has nothing to restore, so
recovery skips it. One merely missing from the listing keeps the record. A rollout
removed by hand, or by a native delete interrupted after removing it, leaves the
thread's metadata behind: the subtree listing still names the thread, and archive and
unarchive, which move the rollout, refuse it. When one of them refuses an agent that
passes the deletion test, recovery leaves that agent as it is and warns. A record
whose session passes the test is removed with a warning, after the spawned agents
still listed under it (a rollout removed by hand leaves them) get their saved
visibility back. The test needs no rollout of the thread left under `sessions/` or
`archived_sessions/`, linked folders below them included, and a daemon that
either refuses to read it (native delete removes the rollouts before it succeeds) or
reads it from metadata whose rollout path no longer exists. Native refusals all
share one error code, so a refusal alone keeps the record, and so does a path or
folder that cannot be checked, which the recovery message then names. The
search covers `sessions/` both before and after `archived_sessions/`, so a rollout
that a concurrent unarchive moves is still found.
A fresh helper
cannot force unsubscribe another client. The takeover's Unix WebSocket management
client uses the native management identity and does not modify daemon login.
`thread/read` reports each loaded thread's `status` (`idle`, `active`, `notLoaded`,
`systemError`); anything but idle or systemError counts as possibly running.
Offline native fixtures exercise idle handoff without a prompt, the scoped picker
release, the root daemon naming the session an account backend's `--last` opens,
both history formats, visible children, archived grandchildren, a loaded spawned
agent and an unrelated loaded writer. Wrapper tests cover running and
status-less sessions, refusal, consent, partial errors, unknown completion, private
recovery metadata and retries. To check a root daemon binary that differs from the client, for
example one still running from before an update:

```sh
CODEX_NATIVE_DAEMON_BINARY=/path/to/codex-0.162.1 \
    python3 -I -B tests/test_codex_sharing_native.py \
    NativeSharingTests.test_daemon_takeover_preserves_uuid_history_and_other_threads
```

Manual repair requires closing that account's clients; native CLI/desktop/IDE clients do not participate in wrapper leases. codex-as never reads or changes the root `auth.json`.
