# Installation

Install `codex` or `claude` first. The kit installer leaves both alone.
During an interactive launch, `codex-as` can [offer a shared Codex update](codex-as.md#codex-updates).
A managed kit install follows a release line or the `main` branch.
You can also run `install.sh` in your own checkout, or link or copy its files.

## Requirements

- Linux or macOS; WSL counts as Linux. Native Windows is not supported.
  The 0.6 line is the only one with `install.ps1`, the managed install of
  the helpers there: its installs keep working, frozen at their release, and
  `pwsh -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\coding-agent-kit\install.ps1" -Uninstall -Purge`
  removes one. `main` has no `install.ps1`, so a new or repaired 0.6
  install downloads it from the `v0.6.0` tag,
  `https://raw.githubusercontent.com/FridrichMethod/coding-agent-kit/v0.6.0/install.ps1`,
  and runs it with `-Channel 0.6` as the
  [v0.6.0 README](https://github.com/FridrichMethod/coding-agent-kit/blob/v0.6.0/README.md)
  describes.
- Python 3.11 or newer, standard library only (run as `python3 -I -B`, the
  launchers with `-S`).
- Bash for `codex-as` (3.2 is enough), POSIX `sh` for `claude-as` and
  `install.sh`, and ordinary POSIX utilities. The managed install also needs
  Git and `tar`.
- Codex CLI 0.161.0 or newer for `codex-as`, the minimum of every launch,
  with usage reserves or without. Claude Code for `claude-as`, and 2.1.296 or
  newer for its usage reserves; its token capture at enrolment is audited for
  2.1.296, and other versions fall back to an explicit manual paste. Neither
  minimum has an upper limit.
- Node.js 22 or newer for the helpers; Git is optional for the status line.
  Usage reserves need no Node.
- Optional: bash-completion or zsh for account-name completion.

The optional [Codex window schedule](codex-as.md#scheduled-window-starts)
follows the installed launcher. Installation and updates never enable it.
If you opted in, run `codex-as --windows --disable` before uninstalling,
moving the launcher or switching to a version without these commands.

## Managed install

Choose what each update installs. The managed root remembers the selection.

| Installer option | Selection |
| --- | --- |
| `--channel main` | the commit advertised at `refs/heads/main` when the update starts, including untagged changes |
| `--channel MAJOR.MINOR` | the newest patch tag in that release line, for example `--channel 0.10` |
| No `--channel` | the remembered channel, or the minor line of the newest release on a first install |

Run this bootstrap to install from `main` or switch an existing managed
install to that channel. It works even when the installed release accepts
only numeric channels. Run `--update` whenever you want to refresh it.

```sh
curl -fsSL https://raw.githubusercontent.com/FridrichMethod/coding-agent-kit/main/install.sh | sh -s -- --channel main
codex-as --version
"${XDG_DATA_HOME:-$HOME/.local/share}/coding-agent-kit/current/install.sh" --update
```

The `main` channel can include breaking changes before a release. Both
launchers show the exact installed commit in [`--version`](account-launchers.md#own-options),
even if several commits have the same version number. To switch to patch
releases, run the bootstrap with a numeric channel or run the installed
`current/install.sh --channel 0.10`. The first managed release line is `0.6`.
Numeric channels keep the same public interface throughout a minor line.

`install.sh` runs as a managed install when no checkout is next to it (piped
to `sh`), with `--managed`, `--channel`, `--update` or `--purge`, and always
in an exported tree of its managed root.

```
install.sh --managed [--channel MAJOR.MINOR|main] [--update] [--prefix DIR]
install.sh --managed --reinstall [--channel MAJOR.MINOR|main] [--prefix DIR]
install.sh --managed --uninstall [--purge] [--prefix DIR]
```

The managed root is `${XDG_DATA_HOME:-~/.local/share}/coding-agent-kit/`:

| Path | Content |
| --- | --- |
| `repo.git` | a bare clone of the repository |
| `releases/vX.Y.Z/` | exported tree of a release tag |
| `releases/main-COMMIT/` | exported tree identified by its full Git commit ID |
| `current` | a link to the active tree, replaced by a rename |
| `channel`, `prefix` | the remembered channel and `--prefix` |
| `.lock` | the lock file |

The installer links these paths to `current/`, with `DIR` as for a
[checkout](#from-a-checkout).

| Link | Target |
| --- | --- |
| `DIR/bin/codex-as`, `DIR/bin/claude-as` | `current/bin/` |
| `${BASH_COMPLETION_USER_DIR:-${XDG_DATA_HOME:-~/.local/share}/bash-completion}/completions/{codex-as,claude-as}` | `current/completions/bash/` |
| `DIR/share/zsh/site-functions/{_codex-as,_claude-as}` | `current/completions/zsh/` |
| `~/.claude/coding-agent-kit/{statusline,notify,check-git-hooks,prune-codex-sessions}.cjs` | `current/helpers/` |

- `--update` needs an existing managed install. A plain managed run can
  also install from scratch. Both restore missing links. With the selected
  tree and links in place, an update prints one `already current` line.
- On `main` a run queries the branch directly with `git ls-remote`. If
  the branch is missing or unavailable the run fails and keeps the active
  install. A tag named `main` cannot substitute for the branch. Numeric
  channels compare `vMAJOR.MINOR.PATCH` tags and move only to newer patches
  unless you explicitly select another line.
- The bootstrap normally hands control to `current/install.sh`. An explicit
  `--channel main` or a repair runs the bootstrap itself. The installer
  exports the selected tree into `releases/` and invokes that tree's
  `install.sh --activate`. It checks the destinations, atomically replaces
  `current` and keeps the previous tree through the switch. A launcher
  resolves its links to a physical directory. A running session can keep
  using that tree while new launches use the updated one.
- The installer refuses a symlink at `releases` before cleaning up temporary
  exports. On the `main` channel it also refuses a foreign `current` path
  and symlinks at the selected export or its `install.sh`.
- `--reinstall` repairs a broken install by exporting the selected tree
  again from a fresh clone. The installer replaces the old clone and tree
  after a successful export. Use
  `curl -fsSL https://raw.githubusercontent.com/FridrichMethod/coding-agent-kit/main/install.sh | sh -s -- --reinstall`.
- A destination is the managed install's own only when it is a symlink whose
  text starts with the managed root's physical path and has no `.` or `..`
  components, with the same refusals as a [checkout install](#from-a-checkout)
  below. Links of a checkout install, Stow's links and every other path are
  refused before anything changes; remove them, or run `--uninstall` from
  their checkout, first.
- The repository is `CODING_AGENT_KIT_REPO_URL` when set, otherwise the one
  the managed root was cloned from, otherwise this repository on GitHub.
- Only one run at a time holds the lock (`flock` on `.lock` through
  `python3`); another run exits 75 and changes nothing. Where the file
  system has no `flock`, as some NFS and Lustre mounts, the lock is the
  directory `.lock.d`, renamed into place with its owner (host, pid, time)
  and removed at exit; one left behind counts as gone when its pid is gone on
  that host or it is older than an hour. A managed root such a mount shares
  between hosts is safe from concurrent runs either way.
- Every git call that can reach the network gives up when a transfer stays
  below 1000 bytes/s for 60 s, ssh after 30 s without a connection or a
  minute without an answer (unless `GIT_SSH_COMMAND`, `GIT_SSH` or
  `core.sshCommand` says how to run ssh), and, where `timeout` exists, after
  300 s in all, so a stalled repository fails the run instead of keeping the
  lock. At a terminal the 300 s end git alone; if its ssh still hangs, press
  Ctrl-C.
- The remembered prefix must be an absolute directory; a run refuses
  another one. After taking the lock, a run removes the temporary links a
  killed run left beside its destinations, and it writes the remembered
  channel and prefix before it renames `current`.
- To move the links to another `DIR`, run `--uninstall` first, then a run
  with the new `--prefix`. The new `--prefix` alone leaves the old launcher
  and zsh links, which a later `--uninstall` does not remove.
- `--uninstall` removes the managed links and reports any other path it
  keeps, then `~/.claude/coding-agent-kit/` if it is empty; `--purge` also
  removes the managed root.
- Every child gets `/dev/null` as stdin and all work starts on the last line
  of `install.sh`, so a truncated download runs nothing.
- Exit 0 on success, `already current` included, 1 on a refusal or error, 2
  on a usage error, and 75 when another run holds the lock. A failed
  download or a destination conflict leaves `current` pointing at the
  active tree. A failed install may leave a clone or exported tree for reuse.

When a run places a link, a managed install prints the zsh `fpath` line, the
helper commands in the home-relative form that
[Claude Code helpers](helpers.md#wiring-the-helpers) shows, and the `PATH`
line, as a checkout install does below.

## From a checkout

```sh
git clone https://github.com/FridrichMethod/coding-agent-kit.git
cd coding-agent-kit
./install.sh                   # or: sh install.sh, ./install.sh --prefix DIR
```

`install.sh [--prefix DIR] [--uninstall]` run from a checkout creates
absolute links into the checkout; `DIR` must be absolute and defaults to
`~/.local`:

| Link | Target |
| --- | --- |
| `DIR/bin/codex-as`, `DIR/bin/claude-as` | `bin/` |
| `${BASH_COMPLETION_USER_DIR:-${XDG_DATA_HOME:-~/.local/share}/bash-completion}/completions/{codex-as,claude-as}` | `completions/bash/` |
| `DIR/share/zsh/site-functions/{_codex-as,_claude-as}` | `completions/zsh/` |

- It checks every destination first. A path is this checkout's own only when
  it is a symlink whose text starts with the checkout's physical path (as
  `pwd -P` prints it) and has no `.` or `..` components. That is the form
  `install.sh` writes, also when you run it through another spelling of the
  path. Any other existing path is refused with its name and what it is: a
  file, a directory, a link into another checkout, a dangling link, every
  relative link, whether Stow made it or you did, and a link you made
  through another spelling of the checkout's path, such as a symlinked
  directory above it or macOS `/var` for `/private/var`. Such a link reaches
  this checkout but is not its own; remove it by hand.
- A destination is refused too when a directory on its way, below `$HOME` or
  below the parent of `DIR`, is a relative symlink. That is the form Stow
  folding writes: a missing `~/.local/bin` becomes a link into another
  repository's package, and a new link there would land in that repository.
  Absolute directory links are accepted, and so is any link above both,
  such as macOS `/var`; `$HOME` itself and the links above it are accepted
  for every `DIR`. Stow with `--no-folding`, or create such a directory (for
  example `~/.local/bin`) before you stow.
- A destination whose nearest existing parent is not a writable directory is
  refused too, naming that parent. A refusal exits 1, and nothing changes.
- Otherwise it creates or replaces the links, so a second run is a no-op.
  `git pull` needs no reinstall.
- `--uninstall` removes only this checkout's own links and reports any other
  path it keeps; directories stay. It first refuses, exit 1 with nothing
  changed, when an own link is in a directory it cannot write, or when a
  directory on the way cannot be searched, so it cannot tell what is there.
  Give it the same `--prefix` and environment as the install.
- A link of this checkout whose target has moved or gone within it, as after
  a release that moved a file, is still its own: a reinstall replaces it and
  `--uninstall` removes it. A moved or deleted checkout leaves dangling links
  that count as foreign: remove them by hand, or run `--uninstall` from the
  old place first.
- Exit 0 on success, 1 on a refusal or error, 2 on a usage error. It never
  writes a configuration file and starts no login.

A checkout install then prints what it cannot do for you:

```
zsh: unless fpath has it, add this before compinit (with oh-my-zsh, before sourcing it):
  fpath=("/home/u/.local/share/zsh/site-functions" $fpath)
Claude Code helpers, as commands in settings.json:
  statusLine:             node "/home/u/src/coding-agent-kit/helpers/statusline.cjs"
  Notification hook:      node "/home/u/src/coding-agent-kit/helpers/notify.cjs"
  PreToolUse hook (Bash): node "/home/u/src/coding-agent-kit/helpers/check-git-hooks.cjs"
Codex helper, as an async SessionStart hook in ~/.codex/hooks.json:
  node "/home/u/src/coding-agent-kit/helpers/prune-codex-sessions.cjs"
PATH: add /home/u/.local/bin
```

The `PATH` line appears only when `DIR/bin` is not on `PATH`.
[Claude Code helpers](helpers.md#wiring-the-helpers) shows how these
commands go into Claude Code's `settings.json`.

## Linking or copying the files

Instead of `install.sh` you can link or copy the files yourself. A launcher
follows its own symlinks (up to 40) to `bin/..` and runs `lib/<tool>/launch.py`
there, and `bin/..` has the shape of a `~/.local` prefix: link `bin/codex-as`
and `bin/claude-as` from any directory on `PATH`, or copy them and
`lib/{codex-as,claude-as,coding-agent-kit}/` into `PREFIX/bin` and
`PREFIX/lib`. Put the completions wherever your shell loads them; they call the
launchers by name. A launcher without its `lib/` reports
`incomplete install at ROOT (missing lib/<tool>/launch.py)` and exits 1, and
one without `docs/` beside its `bin/` points `--help` at the GitHub copy of
[docs/account-launchers.md](account-launchers.md).

To use the helpers from copied files, copy or link `helpers/*.cjs` where your
Claude Code settings name them; [Claude Code helpers](helpers.md#wiring-the-helpers)
shows the commands.
