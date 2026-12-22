"""Supervise native Codex with fixed account authentication and shared state.

With a usage reserve on, a launch that runs Codex's model work in this process
is guarded: it gets the reserve guard's hooks (GUARD_HOOKS, as -c values before
the caller's arguments), goals off (GOALS_OFF) and in the TUI Codex Cloud off
(CLOUD_OFF), the guard's variables and a file for the notes of the turns Codex
runs those hooks for, headed by the login's tag (guard_launch.prepare), and,
after Codex exits, the account's usage (remember: from those turns when a
rollout the hooks named shows a turn, by creator and time when none does but a
hook ran, else nothing) and a check that Codex ran the hooks.
"""

import sys

# Before any other import, which an older Python may lack, and in a file whose grammar Python 3.6 reads.
if sys.version_info < (3, 11):
    sys.exit("codex-as: Python 3.11+ is required (no dependencies installed).")

from contextlib import closing, nullcontext
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import tempfile
import termios
import time


# python3 -I puts no script directory on sys.path, so the modules load by path,
# from the real file: a linked launcher uses the kit it belongs to.
LIB = Path(os.path.realpath(__file__)).parent.parent


def load_module(name, path, **dependencies):
    spec = importlib.util.spec_from_file_location("codex_as_" + name, LIB / path)
    module = importlib.util.module_from_spec(spec)
    vars(module).update(dependencies)
    spec.loader.exec_module(module)
    return module


try:
    guard = load_module("check", "codex-as/check.py")
    storage = load_module("layout", "codex-as/layout.py")
    handoff = load_module("handoff", "codex-as/handoff.py")
    usage = load_module("usage", "codex-as/usage.py")
    settings = load_module("config", "coding-agent-kit/config.py")
    metadata = load_module("accounts", "coding-agent-kit/accounts.py")
    reserve = load_module("reserve", "coding-agent-kit/reserve.py")
    guard_launch = load_module("guard_launch", "coding-agent-kit/guard_launch.py")
except (OSError, ImportError, SyntaxError):
    message = f"codex-as: incomplete install at {LIB.parent}"
    print(guard.styled(message, "31", 2) if "guard" in globals() else message, file=sys.stderr)
    sys.exit(1)


SHORT_OPTIONS = {"-l": "--list", "-i": "--info"}
OPTIONS = {*SHORT_OPTIONS, *SHORT_OPTIONS.values(), "--labels", "--show-config", "--windows",
           "--help", "-h", "--version", "-V", "-v"}
# A dash word that is safe to echo back in the hint, as bin/codex-as checks it.
PLAIN = re.compile(r"-[A-Za-z0-9_=.,:/@+-]*")

# The usage reserve guard's hooks, one -c value each: UserPromptSubmit, and PreToolUse for every tool.
# Codex trusts a hook by a hash of its definition, under a key that names the session flags, the event
# and the hook's place, so these strings are the same on every launch, account, host and kit release:
# a change asks every host to trust the hooks again. The hook's shell takes the interpreter and the
# guard's path from the launch's environment (CODING_AGENT_KIT_GUARD_PYTHON and _SCRIPT).
GUARD_HOOKS = (
    r'hooks.UserPromptSubmit=[{hooks=[{type="command",command="\"$CODING_AGENT_KIT_GUARD_PYTHON\" -I -B -S \"$CODING_AGENT_KIT_GUARD_SCRIPT\" prompt",timeout=20}]}]',
    r'hooks.PreToolUse=[{hooks=[{type="command",command="\"$CODING_AGENT_KIT_GUARD_PYTHON\" -I -B -S \"$CODING_AGENT_KIT_GUARD_SCRIPT\" tool",timeout=20}]}]',
)
# The [hooks.state] keys of GUARD_HOOKS, by source, event and place; enabled = false there skips a hook.
HOOK_KEYS = ("/<session-flags>/config.toml:user_prompt_submit:0:0", "/<session-flags>/config.toml:pre_tool_use:0:0")
# A goal run continues on its own without a prompt, so a denied tool call would repeat without end;
# a guarded launch turns goals off. --disable checks the feature name, and native Codex applies it after
# every -c value, root or subcommand, and after --enable. clap keeps one --disable list, which a
# --disable after a subcommand replaces, so the -c value has to hold on its own: a caller's --enable
# goals and a -c value that could turn goals on (check.enables_goals) are refused.
GOALS_OFF = ("-c", "features.goals=false", "--disable", "goals")
# The TUI can move a conversation to Codex Cloud, by a key or by /new after a saved choice, and no hook of
# this command line runs there. A Codex older than the feature warns about the key, or refuses it with
# --strict-config.
CLOUD_OFF = ("-c", "features.tui_multi_backend=false")
CLOUD_SINCE = (0, 165, 0)
# What a guarded launch adds to its message when it refuses.
WITHOUT = ("; to launch without usage reserves, run codex-as --reserve-5h off --reserve-weekly off {account} "
           "with the same arguments.")


def guard_fingerprint():
    """The first 16 hex digits of the SHA-256 of GUARD_HOOKS joined by newlines: the name of the
    host-wide marker that the guard's tool hook has run under Codex with these definitions."""
    return hashlib.sha256("\n".join(GUARD_HOOKS).encode("ascii")).hexdigest()[:16]


def shown(word):
    """What the hint echoes of a plain dash word: the part before the first =, since a value or a
    secret may follow it, or None when that part holds sk- or names an own option."""
    word = word.partition("=")[0]
    return None if "sk-" in word.lower() or word in OPTIONS else word


def enroll(layout, codex):
    if os.path.lexists(layout.target):
        guard.credential(layout.target)
        return
    tty = guard.terminal(f"no account {layout.name}; an interactive controlling terminal is required to log in and save it.")
    try:
        tty.write("Existing accounts: " + (", ".join(guard.accounts(layout.secrets)) or "(none)") + "\n")
        guard.confirm(tty, f"Account {layout.name} does not exist. Login and save a new account?")
        with tempfile.TemporaryDirectory(prefix="codex-as-login-") as temp:
            env = os.environ.copy()
            env["CODEX_HOME"] = temp
            # Login must not pick up the shared runtime database.
            env.pop("CODEX_SQLITE_HOME", None)
            result = subprocess.run([codex, "-c", 'cli_auth_credentials_store="file"', "login", "--device-auth"],
                                    env=env, stdin=tty, stdout=tty, stderr=tty)
            if result.returncode:
                guard.fail("native device login failed/cancelled; no credentials imported. Device login must be enabled by the account/workspace.")
            raw = guard.credential(Path(temp) / "auth.json")
            layout.secrets.mkdir(mode=0o700, exist_ok=True)
            guard.directory(layout.secrets, private=True)
            guard.exclusive(layout.target, raw)
            layout.enrolled = True
            tty.write(f"Credentials saved for account {layout.name}.\n", "32")
    finally:
        tty.close()


# Set from the caller in __main__: the launcher itself creates files under umask 077.
CALLER_UMASK = -1
# A child killed by one of these is re-raised, so the caller sees what native Codex shows.
RERAISED = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT, signal.SIGKILL, signal.SIGPIPE}


def signal_group(child, signum):
    try:
        os.killpg(child.pid, signum)
    except ProcessLookupError:
        pass


class Supervision:
    """From just before native Codex starts until post-run repair ends: forward termination
    (SIGTERM, SIGHUP, SIGQUIT) to it and ignore Ctrl-C, which the terminal already delivers to
    its whole process group. An unattended request has its own process group, so forward Ctrl-C
    there too. Termination after it exits waits for the repair to finish, then ends the launcher."""

    def __init__(self):
        self.child, self.pending, self.late, self.previous = None, [], [], {}
        self.separate_group = False
        self.interrupted = None

    def forward(self, signum, frame):
        # A probe or updater may catch the signal and still exit successfully.
        self.interrupted = self.interrupted or signum
        if self.child is None:
            self.pending.append(signum)
        elif signum == signal.SIGINT and not self.separate_group:
            return
        elif self.child.poll() is None:
            if self.separate_group:
                signal_group(self.child, signum)
            else:
                self.child.send_signal(signum)
        else:
            self.late.append(signum)

    def __enter__(self):
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            # One that the caller ignores, as nohup does with SIGHUP, stays ignored and is not forwarded.
            if signal.getsignal(signum) is not signal.SIG_IGN:
                self.previous[signum] = signal.signal(signum, self.forward)
        SUPERVISION.append(self)
        return self

    def __exit__(self, *error):
        SUPERVISION.remove(self)
        for signum, handler in self.previous.items():
            signal.signal(signum, handler)
        if self.late:
            exit_status(-self.late[0])


SUPERVISION = []
PROBE_TIMEOUT = 10
REQUEST_TIMEOUT = 120


def spawn(command, env, fd=None, *, unattended=False, stdout=subprocess.DEVNULL, cwd=None):
    """Unattended children get their own process group so signals and deadlines cover native wrappers too.
    The others also keep the caller's descriptors, as from a shell: an argument may name one (<(...))."""
    if unattended:
        options = dict(stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.DEVNULL, process_group=0,
                       pass_fds=() if fd is None else (fd,))
    else:
        options = dict(close_fds=False)
        if fd is not None:
            os.set_inheritable(fd, True)
    for supervision in SUPERVISION:
        supervision.child = None  # queue signals during exec startup even after a completed version probe
    child = subprocess.Popen(command, env=env, cwd=cwd, umask=CALLER_UMASK, **options)
    for supervision in SUPERVISION:
        supervision.separate_group = unattended
        supervision.child = child
        for signum in supervision.pending:
            supervision.forward(signum, None)
        supervision.pending.clear()
    return child


def check_version(codex, *, unattended):
    """Return status and, for a foreground release build, its version. Unattended probes stay quiet."""
    command = [codex, "--version"]
    if not unattended:
        version = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, check=False)
        return version.returncode, None if version.returncode else guard.codex_version(version.stdout, stable_only=True)
    with spawn(command, None, unattended=True, stdout=subprocess.PIPE) as child:
        try:
            output, _ = child.communicate(timeout=PROBE_TIMEOUT)
            # Even a wrapper that catches the signal and prints a valid version must not start a request.
            signum = SUPERVISION[-1].interrupted
            if signum:
                return -signum, None
            if not child.returncode:
                guard.codex_version(output.decode())
                return 0, None
        except subprocess.TimeoutExpired:
            signal_group(child, signal.SIGKILL)
            guard.fail("Codex version check timed out; no launch performed.")
        except ValueError:
            guard.fail("cannot verify Codex version %d.%d.%d or newer; no launch performed." % guard.MINIMUM_VERSION)
    guard.fail(f"codex --version failed with status {child.returncode}; no launch performed.")


def run_native(command, env, fd=None, *, timeout=None, cwd=None):
    """Run native Codex; the result is negative for a signal, like Popen.returncode."""
    child = spawn(command, env, fd, unattended=timeout is not None, cwd=cwd)
    try:
        return child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        signal_group(child, signal.SIGKILL)
        child.wait()
        guard.warn("Codex timed out; the usage window start could not be confirmed.")
        return 1


def exit_status(result):
    if result >= 0:
        return result
    if -result in RERAISED:
        try:
            if -result != signal.SIGKILL:  # its disposition cannot change, and it always kills
                signal.signal(-result, signal.SIG_DFL)
            os.kill(os.getpid(), -result)
        except OSError:
            pass
    return 128 - result


def noted_turns(state):
    """(owner tag or None, {rollout below sessions/: set of turns}) of the notes of the guarded launch with
    prefix STATE (STATE.turns), as usage.turn_notes() reads them; None without a state or a notes file, and
    on any error. Read as blocked_message() reads STATE.blocked: never through a link, a regular file only,
    at most usage.NOTES + 1 bytes."""
    try:
        fd = os.open(state + ".turns", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except (OSError, TypeError):
        return None
    try:
        regular = stat.S_ISREG(os.fstat(fd).st_mode)
    except OSError:
        regular = False
    if not regular:
        os.close(fd)
        return None
    try:
        with os.fdopen(fd, "rb") as stream:
            return usage.turn_notes(stream.read(usage.NOTES + 1))
    except (OSError, ValueError, TypeError, AttributeError, UnicodeError, RecursionError):
        return None


def recorded(layout, raw, state):
    """(snapshot or None, viewed, matching login tag or None) from the turns the hooks named (noted_turns of STATE):
    the newest snapshot of the general family in those turns of the rollouts those hooks were called in,
    whoever created the thread, and whether the part read of any such rollout, its last usage.TAIL bytes,
    names a turn at all (usage.witnessed): that rollout is viewed, and what stands there outside the noted
    turns is not this launch's, so a viewed rollout without a snapshot of them gives none. (None, False, None)
    without a noted turn: no guard, hooks that Codex did not run or whose events named no turn, or a guard
    older than the notes. A snapshot found also goes into the account's attested usage, codex-usage-NAME.json
    beside the launch's state, when RAW, the login read after the run, has the tag the launcher noted at the
    start; that write is best effort on its own, so it never keeps the account record from its snapshot."""
    notes = noted_turns(state)
    if not notes or not notes[1]:
        return None, False, None
    snapshot, rel, viewed = usage.witnessed(layout.root, notes[1], skew=SKEW)
    tag = None
    if snapshot is not None and notes[0] is not None:
        try:
            if usage.tag(storage.owner(raw)) == notes[0]:
                tag = notes[0]
                usage.keep(metadata, Path(os.path.dirname(state)) / f"codex-usage-{layout.name}.json", notes[0],
                           snapshot, None, rel, os.path.basename(state))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, UnicodeError, RecursionError):
            pass
    return snapshot, viewed, tag


def remember(config, layout, raw=None, plan=None, begun=None, state=None):
    """Best effort, for --info: this login's email and plan, and after a run (PLAN) the last
    rate limits that belong to the run. Never fails a launch and writes no token. STATE is the launch's
    prefix in the guard directory, or None without a guard. After a run without a guard they come from
    the scan of every earlier release (usage.latest), which reads by id the thread the run resumed or
    recovered, and this account's rollouts of the days around the run by their creator. After a guarded
    run that viewed a rollout its hooks named (recorded) they come from the noted turns alone, whoever
    created the thread, and go into the account's attested usage as well; no snapshot there leaves the
    stored usage as it is. After a guarded run that viewed none they come from the scan when a hook ran
    (STATE.ran.prompt or STATE.ran.tool: hook events without a turn id, or rollouts without turn ids, so
    the turns cannot be read), and the stored usage stays when none ran (a session without a prompt, or
    hooks that Codex did not run, which the check after the run reports). BEGUN is the moment before
    Codex started; the scan opens a rollout when its file time is at most SKEW before BEGUN, as
    run_threads opens them, since a file server's clock may lag this host's, and counts a snapshot only
    when its own line is stamped from BEGUN on, to the millisecond as in span, so what an earlier run
    left in a session this run resumed, perhaps another account's and perhaps an instant before this
    launch, is never recorded as this account's. The record takes the newest snapshot by its own time.
    Return (login tag, snapshot) only from this login's noted turns, never the scan or stored data."""
    witnessed = None
    try:
        if raw is None:
            raw = guard.credential(layout.target)
        email, kind = storage.profile(raw)
        seen = None
        if plan is not None:
            seen, viewed, tag = recorded(layout, raw, state)
            if tag is not None:
                witnessed = tag, seen
            ran = state is not None and any(os.path.lexists(f"{state}.ran.{hook}") for hook in ("prompt", "tool"))
            if not viewed and (state is None or ran):
                seen = usage.latest(layout.root, set(plan.continued), storage.owner(raw), begun - STAMPED, time.time(),
                                    skew=SKEW)
        # The old record is read only after the scan, just before the write, so a run of
        # this account that finished meanwhile keeps its newer snapshot.
        path = metadata.directory(config, create=True) / f"codex-{layout.name}.json"
        try:
            old = metadata.read(path) or {}
        except ValueError:
            old = {}
        # Another email is another login under this name: the stored usage is not its own.
        last = old.get("usage") if old.get("email") == email and isinstance(old.get("usage"), dict) else None
        known = last.get("seen_at") if last else None
        # Concurrent runs of one account: the newest snapshot wins, by its own time.
        if seen and (not isinstance(known, int) or seen["seen_at"] > known):
            last = seen
        record = {"email": email, "plan": kind, "usage": last}
        metadata.write(path, {key: value for key, value in record.items() if value is not None})
    except (OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        pass
    return witnessed


MENDED = ("Codex had replaced the account session_index.jsonl link with a copy of its own, as it does when it deletes "
          "a session; its new thread names joined the shared index, the deleted sessions left it, and the link is "
          "restored.")


def post_run(layout, baseline):
    """Repair or report the account link after native Codex exits; never changes the exit code.
    Returns whether this launch was the account's last client (False when that was not told)."""
    replaced = "Codex replaced the account auth.json link with a regular file; "
    last = False
    try:
        if not os.path.lexists(layout.auth):
            guard.warn(f"Codex removed the account auth.json link, as a logout or new login inside Codex does; both "
                       f"revoke the tokens in {layout.target}. To log in again, move that file aside under a "
                       f"name that does not match codex-NAME.json, then run: codex-as {layout.name}")
            return False
        unlinked = not layout.auth.is_symlink()
        # A session deleted in the account home (codex delete, /delete, thread/delete) replaces the index link.
        index = layout.home / storage.INDEX
        unindexed = not index.is_symlink() and index.is_file()
        last = layout.acquire()
        if unindexed and not last:
            guard.warn(f"Codex replaced the account {storage.INDEX} link with a copy of its own, as it does when it "
                       f"deletes a session; the last client of this account to exit restores it.")
        if last:
            layout.repair(baseline)
            if unlinked:
                guard.warn(replaced + "credentials were imported into secrets and the link restored.")
            if layout.mend_index():
                guard.warn(MENDED)
            current = layout.validate()
        elif unlinked:
            guard.warn(replaced + "the last client of this account to exit repairs it.")
            return False
        else:
            current = guard.credential(layout.target)
        if baseline is not None and not storage.same_identity(current, baseline):
            guard.warn(f"{layout.target} now holds a different ChatGPT user than when this launch started; "
                       f"codex-as {layout.name} uses that user from now on.")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError, RuntimeError) as error:
        guard.report(error)
    finally:
        layout.close()
    return last


def refuse(account, reason):
    guard.fail(f"{account}: {reason}" + WITHOUT.format(account=account))


def unguardable(account, plan):
    """Refuses, with a reserve on, a launch form or a caller's option that the guard's hooks cannot cover."""
    if plan.form == "refused" and plan.command == "git-credential":
        refuse(account, "codex git-credential with no OPERATION (get, store, erase or capability) as its first word is a "
                        "prompt to a Codex before 0.169.0, which has no git-credential command, and would run model work "
                        "without the usage reserve guard's hooks")
    if plan.form == "refused":
        name = "debug app-server" if plan.command == "debug" else plan.command
        # Each is refused as a whole, also a subcommand of it that runs no model work itself (cloud list), but for
        # app-server's schema generators, which are plain (check.SCHEMAS).
        refuse(account, f"codex {name} can run model work where the usage reserve guard's hooks cannot see or stop it")
    if plan.hooks_override:
        refuse(account, "a -c or --config value under hooks would meet the usage reserve guard's hooks, which "
                        "codex-as passes as -c values of its own")
    if plan.hooks_disabled:
        refuse(account, "--disable hooks or a -c value under features turns off the hooks that enforce usage reserves")
    if plan.goals_on:
        refuse(account, "--enable goals, or a -c value that sets features.goals or replaces the features table, would "
                        "turn on the goals that a launch with usage reserves keeps off: a goal continues on its own "
                        "after a denied tool call")
    if plan.ephemeral:
        refuse(account, "--ephemeral keeps no session rollout, from which the usage reserve guard reads the "
                        "session's usage")
    if plan.ignore_user_config:
        refuse(account, "--ignore-user-config skips the configuration that holds Codex's trust of the usage reserve "
                        "guard's hooks")
    if plan.worktree:
        # Codex records such a session's cwd as CODEX_HOME/worktrees/ID/DIR, never the launch directory. The launch
        # checks read the launch directory's project layers; run_threads follows a TUI's sessions there, but not a
        # headless run's. Refused for every form (the TUI's own /worktree is followed).
        refuse(account, "--worktree runs the session in a Git worktree that Codex creates under its home, whose project "
                        "configuration the launch checks do not read, and where the check after a headless run does not "
                        "look for the session to tell whether Codex ran the usage reserve guard's hooks")


def guarded(config, account, plan, layout):
    """The checks of a guarded launch that read the Codex configuration and the guard's directory, all
    before a missing account is offered a login. Returns (guard directory, marker, account record); the
    record's path goes into the launch, though the Codex guard reads the account's attested usage."""
    off = storage.hooks_off(guard, layout.root, plan.cwd, plan.profile, layout.home)
    if off is not None:
        refuse(account, f"{off} turns the hooks feature off under [features], so Codex would not run the usage "
                        "reserve guard's hooks")
    off = storage.hook_off(guard, layout.root, HOOK_KEYS, plan.profile, layout.home)
    if off is not None:
        refuse(account, f"{off} turns a usage reserve guard hook off under [hooks.state], so Codex would not run it")
    managed = storage.goals_on(guard)
    if managed is not None:
        refuse(account, f"{managed} sets goals under [features], which native Codex applies over the goals off of a "
                        "launch with usage reserves: a goal continues on its own after a denied tool call")
    # A missing account logs in with a device code, which always gives a ChatGPT user and workspace.
    if os.path.lexists(layout.target):
        raw = guard.credential(layout.target)  # refused as for every launch when it is unusable
        try:
            owner = storage.owner(raw)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, UnicodeError, RecursionError):
            owner = None
        if owner is None:
            refuse(account, "this login names no ChatGPT user and workspace, as an API key login does: it reports no "
                            "usage windows for the usage reserve guard, and its sessions cannot be told from other "
                            "accounts'")
    directory = metadata.directory(config, create=True, name="guard")
    marker = directory / ("codex-hooks-" + guard_fingerprint())
    if plan.form == "headless" and not os.path.lexists(marker):
        refuse(account, "Codex has not run the usage reserve guard's tool hook on this host yet, and a headless run "
                        "skips hooks that are not trusted without a word: start codex-as "
                        f"{account} once interactively, trust the hooks in \"Hooks need review\" and let it run one "
                        "tool call")
    return directory, marker, metadata.directory(config, create=True) / f"codex-{account}.json"


# The guard's block message is its own text; what is printed of it is bounded and plain.
BLOCKED_LIMIT = 16 * 1024
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def blocked_message(state):
    """The guard's latest block message in the launch with prefix STATE, or None."""
    try:
        fd = os.open(state + ".blocked", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    # Checked on the descriptor itself: Python refuses to wrap a directory's, and a FIFO is never read.
    try:
        regular = stat.S_ISREG(os.fstat(fd).st_mode)
    except OSError:
        regular = False
    if not regular:
        os.close(fd)
        return None
    with os.fdopen(fd, "rb") as stream:
        raw = stream.read(BLOCKED_LIMIT)
    return CONTROL.sub("", raw.decode("utf-8", "replace")).strip() or None


# Codex stamps rollout lines in milliseconds, truncated: a line written at or after a moment is stamped
# no more than this before it.
STAMPED = 0.001
# The session_meta source of the sessions each guarded form starts: the TUI's, and exec's and review's.
SOURCES = {"interactive": "cli", "headless": "exec"}
HEADS = 1024  # session_meta lines read after a run
RELEVANT = (b"token_count", b"response_item", b"token_usage_record", b"compacted")  # the lines activity() parses
# A rollout is opened after a run when its file time is at most this many seconds before the run: on a
# network home directory the file's time comes from the file server's clock, which may lag this host's
# (Kerberos, under which NFSv4 often runs, refuses a skew above 5 minutes). The lines' own times, which
# Codex writes with this host's clock, decide what is the run's, for the check after the run (span) and
# for the account record of a run that the scan records (usage.latest, see remember); after a guarded run
# that viewed a rollout its hooks named, the noted turns decide, and usage.witnessed stops at a rollout
# whose file time lies more than usage.SLACK + SKEW before the newest reading it found. SKEW widens which
# files are opened, never which lines count.
SKEW = 300
CHUNK = 1 << 16


def session_meta(path):
    """The payload of the session_meta line that starts the rollout at PATH, or None; reads up to that
    line's end only (at most usage.FIRST_LINE bytes), never through a link and never from a FIFO."""
    with usage.opened(path) as stream:
        head = b""
        while b"\n" not in head and len(head) < usage.FIRST_LINE:
            chunk = stream.read(CHUNK)
            if not chunk:
                break
            head += chunk
    try:
        line = json.loads(head.split(b"\n", 1)[0])
    except (ValueError, RecursionError):
        return None
    payload = line.get("payload") if isinstance(line, dict) and line.get("type") == "session_meta" else None
    return payload if isinstance(payload, dict) else None


def same_place(path, cwd):
    try:
        return isinstance(path, str) and os.path.isabs(path) and os.path.realpath(path) == os.path.realpath(cwd)
    except ValueError:  # a NUL in the recorded path
        return False


def inside(path, directory):
    """Whether PATH, an absolute path, lies below DIRECTORY once both are resolved."""
    try:
        if not (isinstance(path, str) and os.path.isabs(path)):
            return False
        path, directory = os.path.realpath(path), os.path.realpath(directory)
    except ValueError:  # a NUL in the recorded path
        return False
    return path != directory and os.path.commonpath((path, directory)) == directory


def span(stream, begun, ended):
    """The lines of a rollout stamped between BEGUN and ENDED: read back from the end of STREAM,
    usage.TAIL bytes at a time, to the lines from before BEGUN; a line whose time cannot be read never
    counts."""
    for lines in usage.backwards(stream):
        earlier = False
        for raw in lines:
            stamp = usage.STAMP.match(raw)
            when = usage.moment(stamp[1].decode("ascii", "replace")) if stamp else None
            if when is None or when > ended:
                continue
            if when < begun - STAMPED:
                earlier = True
                continue
            yield raw
        if earlier:
            break


def turned(path, cwd, begun, ended):
    """Whether a turn of the session at PATH began in CWD (in any directory when CWD is None) between
    BEGUN and ENDED: Codex starts each turn with a turn_context line that holds the session's working
    directory. Without --all, exec resume continues only a session of its own directory, whose turns
    record it. With --all it may continue a session of any directory, and the directory its turn
    records is its own with codex-cli 0.169.0 but the session's with 0.173.0 and 0.174.0, so there a
    turn in any directory counts. None when the session has lines in that span but no turn
    began in it, so where cannot be told; False when it has no line there, or its turns began
    elsewhere."""
    written = turns = False
    try:
        with usage.opened(path) as stream:
            for raw in span(stream, begun, ended):
                written = True
                found = usage.parsed(raw) if b"turn_context" in raw else None
                if found and found[1] == "turn_context":
                    if cwd is None or same_place(found[2].get("cwd"), cwd):
                        return True
                    turns = True
    except OSError:
        pass
    return None if written and not turns else False


def run_threads(root, plan, owner, begun, ended, alone):
    """The sessions this guarded run may have written, as (SURE, EITHER, MAYBE): lists of groups, each
    the rollout paths of one session and of its sub-agents (whose session_meta names it as session_id,
    or as parent). The run wrote every group of SURE, one group of EITHER if it wrote any, which one
    cannot be told, and any of MAYBE, perhaps none: the others are other clients' of the account.

    They are the sessions the run resumed or recovered by id (SURE), and the sessions of this account
    (OWNER, the creator in each rollout's session_meta; None, when the login no longer tells it, counts
    only those named by id) that started in this run's span, BEGUN to ENDED, in its directory, from its
    kind of Codex: source cli for the TUI, resume and fork, exec for exec and review. So a codex-as exec
    run from a TUI is not the TUI's, nor a TUI the exec's, nor a run in another directory either's; a
    guardian review runs no user hook and never counts. A headless run starts one session (exec resume
    by id none; exec resume without an id one when it finds no session of the directory to continue), so
    when more started here, other headless runs of the account did too: they are EITHER. A TUI may start
    several: SURE when ALONE, MAYBE when another codex-as client of the account ran at the run's start or
    end or arrived during it (not ALONE), which may be a second TUI here.

    A TUI also moves its work to new sessions of its own elsewhere (measured with codex-cli 0.169.0): /cd
    forks the conversation into the new directory, in a session that names the one it left as its
    forked_from_id; /worktree starts one in a worktree that Codex manages under CODEX_HOME/worktrees
    (ROOT/worktrees, which every account home links); fork starts one from the session it forks, in that
    session's directory by default. These go where the run's sessions here go (a /cd fork where the
    session it names went, along a chain of them). Any other new session of the account elsewhere that
    the TUI's kind of Codex started may be its own, after /cd and /new, or another client's: MAYBE.

    A form that can switch to an older session it does not name appends to one of this account's older
    sessions, of any day: an interactive form (the TUI, resume and fork) to one of any directory, so
    every such session written during the run is SURE when ALONE and MAYBE otherwise; exec resume
    without an id to one in which it begins a turn (turned): in its directory, or with --all in any
    directory, so each such session is EITHER. When it has no such session and started none here, each
    older session written during the run in which no turn began is MAYBE, since its own may be one of
    them (a Codex release that stops recording a turn's directory), never one whose turns began
    elsewhere.

    Only rollouts whose file time is at most SKEW before BEGUN are opened, at most HEADS session_meta
    lines, the oldest start first, whatever account wrote them."""
    named = set(plan.continued)
    found = []
    for path in (Path(root) / "sessions").glob("*/*/*/rollout-*.jsonl"):
        match = usage.NAME.fullmatch(path.name)
        if not match:
            continue
        try:
            info = path.lstat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_mtime >= begun - SKEW:
            found.append((match[1] not in named, path.name, match[1], path))
    resumes = plan.command == "exec-resume" and not plan.forked  # appends to a session
    interactive = plan.form == "interactive"
    sure, either, maybe, agents, moved, untold = {}, {}, {}, [], [], {}
    # Where the run's sessions that it does not name go, new or older alike.
    unnamed = either if not interactive else sure if alone else maybe
    for _, _, thread, path in sorted(found)[:HEADS]:
        try:
            meta = session_meta(path)
        except OSError:
            continue
        if thread in named:
            sure.setdefault(thread, []).append(path)
            continue
        if meta is None:
            continue
        source = meta.get("source")
        if isinstance(source, dict):  # a sub-agent: a guardian review runs no user hook
            if meta.get("thread_source") != "guardian_review":
                agents.append((meta, path))
            continue
        if owner is None or usage.created_by(meta) != owner:
            continue
        start = usage.moment(meta.get("timestamp"))
        if start is None:
            continue
        if start >= begun - STAMPED:
            if start > ended or (resumes and named) or source != SOURCES[plan.form]:
                continue
            parent = guard.session_id(meta.get("forked_from_id"))
            if same_place(meta.get("cwd"), plan.cwd) or interactive and (
                    inside(meta.get("cwd"), Path(root) / "worktrees")
                    or plan.forked and parent is not None and plan.recover_id in (None, parent)):
                unnamed.setdefault(thread, []).append(path)
            elif interactive:
                moved.append((parent, thread, path))
        elif interactive:
            unnamed.setdefault(thread, []).append(path)
        elif resumes and not named:
            place = turned(path, None if plan.everywhere else plan.cwd, begun, ended)
            (unnamed if place else untold if place is None else {}).setdefault(thread, []).append(path)
    if resumes and not named and not either:
        maybe.update(untold)  # exec resume's own session is not found: one written without a turn may be it
    # A /cd fork goes where the session it names went, along a chain; any other session elsewhere is MAYBE.
    follow = moved
    while follow:
        follow = [item for item in moved if item[0] in sure or item[0] in maybe]
        for item in follow:
            moved.remove(item)
            (sure if item[0] in sure else maybe).setdefault(item[1], []).append(item[2])
    for _, thread, path in moved:
        maybe.setdefault(thread, []).append(path)
    groups = {**sure, **either, **maybe}
    for meta, path in agents:
        parent = next((key for key in (meta.get("session_id"), meta.get("parent_thread_id"))
                       if isinstance(key, str) and key in groups), None)
        if parent is not None:
            groups[parent].append(path)
    return list(sure.values()), list(either.values()), list(maybe.values())


def this_run(layout, plan, baseline, begun, ended, alone):
    """run_threads for this login, or None when they cannot be told."""
    try:
        raw = guard.credential(layout.target)
    except (OSError, ValueError):
        raw = baseline
    try:
        return run_threads(layout.root, plan, storage.owner(raw) if raw else None, begun, ended, alone)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, UnicodeError, RecursionError):
        return None


def activity(paths, begun, ended):
    """(written, requested, tools) of the rollouts at PATHS between BEGUN and ENDED: a line, a model
    request (a line of a model response, usage.responded, or a usable rate-limit snapshot, which a
    reply without rate-limit headers does not leave), and a call that a tool hook sees. Each rollout is
    read as span() reads it, back to the newest such call, which shows all three; inherited lines never
    count. A session compacted without a user message in that time (/compact) made no request that a hook
    sees. These lines are the only evidence of a model request: nothing else of the run, such as its exit
    status or output, is read."""
    written = requested = False
    for path in paths:
        asked = compacted = prompted = False
        try:
            with usage.opened(path) as stream:
                for raw in span(stream, begun, ended):
                    written = True
                    if not any(word in raw for word in RELEVANT):
                        continue
                    found = usage.parsed(raw)
                    if found is None or usage.inherited(found[0]):
                        continue
                    _, kind, payload, ptype = found
                    if usage.hooked(kind, ptype, payload):
                        return True, True, True
                    if kind == "event_msg" and ptype == "token_count":
                        asked = asked or usage.usable(payload.get("rate_limits")) is not None
                    asked = asked or usage.responded(kind, ptype, payload)
                    compacted = compacted or kind == "compacted"
                    prompted = prompted or kind == "response_item" and payload.get("role") == "user"
        except OSError:
            pass  # what was read of it counts
        requested = requested or asked and (prompted or not compacted)
    return written, requested, False


def missed(views, prompt):
    """What VIEWS (activity() results) show of the guard's hooks that Codex did not run, PROMPT telling
    whether the prompt hook ran: a tool call needs the tool hook, a model request either hook."""
    if any(view[2] for view in views):
        return "the guard's tool hook" if prompt else "the guard's hooks"
    return "the guard's hooks" if not prompt and any(view[1] for view in views) else None


def unenforced(state, threads, begun, ended):
    """What this run shows of the guard's hooks that Codex did not run, as (OWN, UNSURE), each "the
    guard's hooks", "the guard's tool hook" or None. THREADS is run_threads(). OWN is what the run's own
    sessions show: every group of SURE, and of the groups of EITHER written during the run what every
    one shows. UNSURE, when OWN is None, is what any group of EITHER or MAYBE written during the run
    shows, a session that may be this run's or another client's of the account."""
    prompt, tool = (os.path.lexists(f"{state}.ran.{kind}") for kind in ("prompt", "tool"))
    if tool:
        return None, None
    sure, either, maybe = threads
    own = [activity(group, begun, ended) for group in sure]
    either, maybe = ([view for view in (activity(group, begun, ended) for group in groups) if view[0]]
                     for groups in (either, maybe))
    if either:
        own.append(tuple(all(view[index] for view in either) for index in range(3)))
    found = missed(own, prompt)
    return found, None if found else missed([*either, *maybe], prompt)


def after_guarded(plan, account, state, marker, threads, begun, ended, *, show_block=True):
    """After a guarded run: the guard's latest block message of a headless run, which Codex itself
    does not show; then, when this run's THREADS show that Codex did not run the guard's hooks, the
    warning, and the marker goes, so headless runs wait until an interactive launch has trusted them
    again; when only a session that may be another client's shows it, a notice, and the marker stays.
    The marker goes before anything is printed, and printing never fails (check.emit). Return False on a
    missed hook. The unattended request checks for the block file without displaying its contents."""
    missing = unsure = None
    if threads is not None:  # else what the run did cannot be told
        try:
            missing, unsure = unenforced(state, threads, begun, ended)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
            pass
    if missing:
        try:
            os.unlink(marker)
        except OSError:
            pass
    if show_block and plan.form == "headless":
        try:
            message = blocked_message(state)
        except OSError:
            message = None
        if message:
            guard.emit(guard.styled(message, "31", 2))
    if missing:
        guard.warn(f"{account}: the usage reserve was not enforced in this run: Codex did not run {missing} (not "
                   f"trusted, disabled, or managed hooks only). Start codex-as {account} interactively and trust "
                   "them in \"Hooks need review\".")
    elif unsure:
        # Never silent; the marker stays, since the session may be another client's whose hooks ran.
        guard.warn(f"{account}: the usage reserve may not have been enforced in this run: a session of {account} "
                   f"written during it, by this run or by another client of {account}, shows that Codex did not run "
                   f"{unsure} (not trusted, disabled, or managed hooks only), and the check after the run cannot tell "
                   f"which client wrote it. If it was this run, start codex-as {account} interactively and trust them "
                   "in \"Hooks need review\".")
    return missing is None


def configuration():
    config = settings.load()
    for warning in config.warnings:
        guard.warn(warning)
    return config


def window_module(name):
    try:
        return load_module(name, f"codex-as/{name}.py", usage=usage, settings=settings)
    except (OSError, ImportError, SyntaxError):
        guard.fail(f"incomplete install at {LIB.parent}")


def windows(mode, account=None):
    """The user manager calls the same batch as --now, after acknowledging its event."""
    if account is not None:
        config = configuration()
        start = window_module("window").Start(config, account, metadata, reserve)
        if start.enabled and account not in guard.accounts(config.secrets_dir):
            guard.fail(f"{account}: unavailable")
        return start.run(start_request, dry_run=mode is None)
    if mode == "--json":
        config = configuration()
        enrolled = guard.accounts(config.secrets_dir)
        print(json.dumps(window_module("window").plan_accounts(config, enrolled, metadata, reserve)))
        return 0

    launcher = LIB.parent / "bin/codex-as"

    def reconcile(action):
        try:
            config = configuration()
            window = window_module("window")
            batch = window_module("batch")
        except (OSError, ValueError) as error:
            guard.report(error)
            return None
        if mode in ("--enable", "--event"):
            installed = config.home / ".local/bin/codex-as"
            if (config.file != config.home / ".config/coding-agent-kit/config.toml"
                    or config.state_dir != config.home / ".local/state/coding-agent-kit"
                    or not installed.is_file() or not os.access(installed, os.X_OK)
                    or not installed.samefile(launcher)):
                guard.fail("scheduling requires ~/.local/bin/codex-as and the default config and state paths.")
        if mode == "--enable":
            name = next((name for name, enabled in config.window_start if enabled), None)
            if name is None:
                guard.fail("configure at least one [window_start.NAME] before enabling scheduled checks.")
            try:
                metadata.directory(config, name="guard", check=True)
            except FileNotFoundError:
                guard.fail("run a normal guarded Codex session before enabling scheduled checks.")
            # The units find python3, Codex and its interpreter on a PATH of their own, not on the caller's.
            path = window_module("schedule").PATH.replace("%h", str(config.home))
            if subprocess.run(["/bin/bash", installed, name, "--version"], env=dict(os.environ, PATH=path),
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL).returncode:
                guard.fail(f"scheduled checks cannot start Codex with their PATH ({path}).")

        def snapshot():
            enrolled = guard.accounts(config.secrets_dir)
            return window.plan_accounts(config, enrolled, metadata, reserve)["accounts"]

        return batch.reconcile(snapshot, launcher, mode=action)

    if mode in (None, "--now", "--plan"):
        result = reconcile(mode)
        if result is None:
            return 1
        target, failed = result
        if mode == "--plan":
            print("Next target " + reserve.timestamp(target) if target is not None else "No known target")
        return int(failed)
    if sys.platform != "linux" or not os.access("/usr/bin/systemctl", os.X_OK):
        guard.fail("window scheduling requires Linux with systemctl and a systemd user manager.")
    try:
        return window_module("schedule").command(settings.user_home(), mode, reconcile)
    except OSError as error:
        guard.fail(f"window schedule failed ({error.strerror or error}).")


def main(args):
    # Only a guarded launch passes a guard on: inherited guard variables never reach a child.
    guard_launch.clear(os.environ)
    if args and args[0] == "--windows":
        action = args[1] if len(args) > 1 and args[1].startswith("-") else None
        names = args[2:] if action else args[1:]
        if action in (None, "--now"):
            if not names:
                return windows(action)
            if len(names) == 1 and settings.ACCOUNT.fullmatch(names[0]):
                return windows(action, names[0])
        elif not names and action in ("--json", "--plan", "--enable", "--disable", "--status"):
            return windows(action)
        guard.fail("usage: codex-as --windows [NAME | --now [NAME] | --json | --plan | --enable | --disable | --status]")
    if args and args[0] in ("--window-event", "--window-signal"):
        if (len(args) != 1 or not os.environ.get("INVOCATION_ID")
                or os.environ.get("SYSTEMD_EXEC_PID") != str(os.getpid())):
            guard.fail("internal window event requires a systemd service.")
        return windows("--event" if args[0] == "--window-event" else "--signal")
    config = configuration()
    # Reserve flags come before NAME; without them the arguments come back unchanged.
    reserves, args = reserve.split_flags(args)
    args = [SHORT_OPTIONS.get(args[0], args[0]), *args[1:]] if args else args
    if args in (["--list"], ["--show-config"], ["--labels"]) or (len(args) == 2 and args[0] == "--info"):
        # Metadata only: no preflight, no directories, no native CLI and never a credential read.
        if args[0] == "--info":
            if not settings.ACCOUNT.fullmatch(args[1]):
                guard.fail("invalid account name (ASCII letters, digits, _ or -; no leading -).")
            if args[1] not in guard.accounts(config.secrets_dir):
                guard.fail(f"no account {args[1]}.")
            text = metadata.info("codex-as", args[1], config, time.time(),
                                  lambda part, style: guard.styled(part, style, 1))
        elif args[0] == "--labels":
            text = "\n".join(metadata.labels("codex-as", guard.accounts(config.secrets_dir), config))
        else:
            text = "\n".join(guard.accounts(config.secrets_dir)) if args[0] == "--list" else config.show("codex-as")
        if text:
            print(text)
        return 0
    word = shown(args[0]) if args and args[0] not in OPTIONS and PLAIN.fullmatch(args[0]) else None
    if word:
        guard.fail(f"{word} is not a codex-as option; native options go after NAME (codex-as NAME {word} ...)")
    return launch_account(config, args, reserves)


def same_login(layout, baseline, tag):
    """Recheck the managed link, ChatGPT identity and workspace under the shared lease."""
    current = layout.validate()
    return storage.same_identity(current, baseline) and usage.tag(storage.owner(current)) == tag


def start_request(config, account, attempt):
    """One guarded exec. Only the attempt can claim the login or confirm the window from its own reply."""
    if attempt is None:
        guard.fail("a usage window start requires an attempt.")
    # Below the shared /tmp another user could add a .codex or an AGENTS.md of a parent to the request.
    private = metadata.directory(config, create=True, name="guard")
    # A late signal is re-raised only after the temporary project has been removed.
    with Supervision(), tempfile.TemporaryDirectory(prefix="codex-as-request-", dir=private) as directory:
        args = [account, "exec", "-C", directory, "--skip-git-repo-check", "--sandbox", "read-only",
                "-c", 'model_reasoning_effort="low"', "Reply only with OK. Do not use tools."]
        return launch_account(config, args, reserve.Overrides(), attempt)


def executable(config):
    codex = config.which("codex")
    if codex is None:
        guard.fail("Codex is not installed on PATH." if config.codex == "codex"
                   else f"the configured codex executable {config.codex} was not found.")
    return codex


def run_in_root(config, codex, args, *, startup_update=False):
    """An update belongs to the shared installation, even from inside an account shell."""
    env = os.environ.copy()
    env["CODEX_HOME"] = str(config.codex_home)
    env.pop("CODEX_SQLITE_HOME", None)
    # Keep project-local package manager configuration out of the updater.
    with Supervision() as supervision:
        status = run_native([codex, *args], env, cwd="/" if startup_update else None)
    if startup_update and supervision.interrupted:
        return -supervision.interrupted
    return status


def offer_update(config, codex, current):
    """Return None without a menu, zero for Skip, or the native updater's status."""
    if current is None or not all(os.isatty(fd) for fd in (0, 1, 2)):
        return None
    try:
        if os.tcgetpgrp(0) != os.getpgrp() or select.select([0], [], [], 0)[0]:
            return None
        attrs = termios.tcgetattr(0)
        if not (attrs[3] & termios.ICANON and attrs[0] & termios.ICRNL):
            return None
        source = guard.update_source(config, codex)
        if source is None:
            return None
        selected = os.stat(codex)
    except (OSError, ValueError, RuntimeError, termios.error):
        # A detached PTY has no foreground group. Ambiguous paths also opt out.
        return None
    try:
        updates = load_module("updates", "codex-as/updates.py")
    except (OSError, ImportError, SyntaxError):
        guard.warn(f"incomplete install at {LIB.parent}. Skipping the update check.")
        return None
    status = None
    try:
        with closing(guard.Terminal()) as tty, updates.offer(config, metadata, source, current) as offer:
            if offer is None or select.select([tty], [], [], 0)[0]:
                return None
            status = 0  # Revalidate on return even if the terminal goes away.
            # As in Codex, discard partial typeahead just before showing the
            # choices. A queued '1' without a newline is invisible to select.
            termios.tcflush(tty, termios.TCIFLUSH)
            version = ".".join(map(str, current))
            tty.write(f"codex-as: Codex update available ({version} -> {offer.latest})\n"
                      "  1. Update now (codex update for all accounts; may restart Codex's shared background server)\n"
                      "  2. Skip\n"
                      "  3. Skip until next version\n"
                      "Choose [2] ", "36")
            choice = tty.readline().strip()
            if choice == "3" and not offer.dismiss():
                guard.warn("could not save the skipped version.")
            if choice == "1":
                if not os.path.samestat(selected, os.stat(codex)) or guard.update_source(config, codex) != source:
                    guard.warn("the Codex installation changed. Skipping this update.")
                    return 0
                return run_in_root(config, codex, ["update"], startup_update=True)
    except (OSError, ValueError, RuntimeError, termios.error):
        guard.warn("could not check or update Codex. Continuing with the installed version.")
    return status


def launch_account(config, args, reserves, attempt=None, *, allow_update=True):
    if not args or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args[0]):
        guard.fail("invalid account name (ASCII letters, digits, _ or -; no leading -).")
    account, *native_args = args
    policy = reserve.resolve("codex-as", account, reserves, config.usage_reserve)
    # Only the caller's arguments are scanned: the launcher's own values never count as theirs.
    plan = guard.arguments(native_args, config)
    # With a reserve on, the forms that run model work here get the guard; the plain ones (no model
    # work, help and version) launch as without reserves.
    guarding = not policy.off and plan.form != "plain"
    if attempt is not None and not guarding:
        guard.fail(f"{account}: a usage window start requires a configured usage reserve.")
    if guarding:
        unguardable(account, plan)
        try:
            guard_launch.script(LIB)
        except OSError:
            guard.fail(f"incomplete install at {LIB.parent}")
    codex = executable(config)
    if plan.rootless:
        return run_in_root(config, codex, native_args)
    layout = storage.Layout(guard, account, config, nonblocking=attempt is not None)
    profiles = storage.profile_files(layout.root, layout.home, plan.profile)
    check_updates = guard.preflight(account, plan, config, profiles)
    sqlite = storage.shared_sqlite(guard, layout.root, plan.cwd, plan.profile)
    layout.root_check()
    if os.path.lexists(layout.target):
        # A volume that ignores case, as macOS's by default, opens another account's login by this name.
        names = os.listdir(layout.secrets)
        if layout.target.name not in names and layout.target.name.lower() in map(str.lower, names):
            guard.fail(f"no account {account}; a saved account differs from it only in case (codex-as --list).")
    if attempt is not None and not os.path.lexists(layout.target):
        guard.fail(f"no account {account}.")
    status, current = check_version(codex, unattended=attempt is not None)
    if status:
        return status
    if guarding:
        directory, marker, record = guarded(config, account, plan, layout)
        if attempt is not None:
            guard.private_metadata(marker)
    # Validate existing credentials before offering an update, and finish it
    # before acquiring any account lease or taking a session over.
    if os.path.lexists(layout.target):
        guard.credential(layout.target)
        if allow_update and plan.offer_update and check_updates:
            status = offer_update(config, codex, current)
            if status is not None:
                if status < 0 or status in (128 + sig for sig in RERAISED):
                    return status
                if status:
                    guard.warn("Codex update failed, though it may have been applied. Continuing with the installed version.")
                # Even on Skip, files can change while the menu is open.
                # Resolve the command and validate the launch again, once.
                return launch_account(config, args, reserves, attempt, allow_update=False)
    env = os.environ.copy()
    env["CODEX_HOME"] = str(layout.home)
    env["CODEX_SQLITE_HOME"] = str(sqlite)
    command = [codex, "-c", 'cli_auth_credentials_store="file"']
    command += ["-c", "sqlite_home=" + json.dumps(str(sqlite), ensure_ascii=False)]
    if plan.mode == "interactive":
        # The shared launcher already handled updates outside the account home.
        command += ["-c", "check_for_update_on_startup=false"]
        if not plan.no_daemon:
            command.append("--no-daemon")
    if guarding:
        for hook in GUARD_HOOKS:
            command += ["-c", hook]
        command.extend(GOALS_OFF)
        if plan.form == "interactive" and (current is None or current >= CLOUD_SINCE):
            command.extend(CLOUD_OFF)
    command.extend(native_args)
    baseline = None
    try:
        alone = layout.acquire()
        # Every launch that can write sessions arrives, with reserves or without; a plain form writes none.
        try:
            arrived = layout.arrive(alone) if plan.form != "plain" else None
        except OSError:
            arrived = None  # a launch arriving later cannot be told: this one is never alone
        if alone:
            if attempt is None:
                enroll(layout, codex)
            if layout.prepare():
                guard.warn(MENDED)
            layout.share()
        elif not layout.auth.is_symlink():
            guard.fail("account has active clients and authentication needs repair; close all account clients first.")
        # Revalidate after EX->SH, whose conversion may release the lock briefly.
        baseline = layout.validate()
        tag = None
        if guarding:
            # The login's tag heads the launch's notes of its turns: the guard and the run's record attest a
            # reading for this login only (also for an account this launch just enrolled).
            try:
                tag = usage.tag(storage.owner(baseline))
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, UnicodeError, RecursionError):
                tag = None
            if attempt is not None and tag is None:
                guard.fail(f"{account}: cannot identify the ChatGPT login.")
        remember(config, layout, baseline)
        if plan.profile is not None:
            layout.link_profile(plan.profile)
        if plan.unknown and plan.command == "resume":
            # A typo fails in clap only after a takeover would have closed sessions.
            guard.warn("unrecognized option " + ", ".join(plan.unknown) + "; no takeover performed.")
        else:
            handoff.prepare(guard, layout.root, account, plan.resume_id)
            handoff.prepare(guard, layout.root, account, plan.recover_id, take=False)
            if plan.scope is not None:
                handoff.release(guard, layout.root, account, None if plan.scope == "all" else plan.scope,
                                last=plan.last, others=plan.include_non_interactive,
                                login=storage.owner(baseline))
    except BaseException:
        layout.close()
        raise
    # The guard's start time, a whole second: it names this launch's state and bounds what its hooks read.
    started, state = int(time.time()), None
    # The launch's state exists only under Supervision, so a signal never leaves it behind.
    with (Supervision() if attempt is None else nullcontext(SUPERVISION[-1])) as supervision:
        try:
            try:
                if guarding:
                    guard_launch.prune(directory, started)
                    try:
                        state = guard_launch.prepare(env, directory, "codex-as", account, policy, record, started,
                                                     marker=marker, turns=tag)
                    except OSError as error:  # a full disk or a home directory at its quota, say
                        guard.fail(f"{directory}: cannot record this launch's usage reserve state "
                                   f"({error.strerror or error}).")
                    if attempt is None:
                        print(guard.styled("codex-as: " + policy.describe() + "; hooks refuse new prompts and tool calls "
                                           "at a reserve.", "36", 2), file=sys.stderr)
                    elif supervision.late:
                        return 1
                    elif not attempt.claim(tag):
                        return 0
                    else:
                        # A concurrent client can change the login or revoke hook trust during the claim.
                        # Keep the claim even when this final check refuses the launch.
                        guard.private_metadata(marker)
                        if not same_login(layout, baseline, tag) or supervision.late:
                            return 1
                # The span of this run's own lines, for the check after it and for the account record of a run
                # that the scan records.
                begun = time.time()
                if attempt is None:
                    result = run_native(command, env, layout.fd)
                else:
                    result = run_native(command, env, layout.fd, timeout=REQUEST_TIMEOUT)
                ended = time.time()
            finally:
                layout.close()
            # Use a fresh open-file description: surviving descendants still hold SH. Alone: no other
            # client of the account at the run's start or end, and none arrived meanwhile.
            alone = post_run(layout, baseline) and alone and layout.size == arrived
            # A tool hook that ran leaves nothing to look for in the sessions (unenforced).
            threads = (None if state is None or os.path.lexists(state + ".ran.tool")
                       else this_run(layout, plan, baseline, begun, ended, alone))
            witnessed = None
            if os.path.lexists(layout.target):
                witnessed = remember(config, layout, plan=plan, begun=begun, state=state)
            if state is not None:
                enforced = after_guarded(plan, account, state, marker, threads, begun, ended, show_block=attempt is None)
                if attempt is not None and result == 0:
                    if not enforced or os.path.lexists(state + ".blocked") or not os.path.lexists(state + ".ran.prompt"):
                        return 1
                    if not witnessed:
                        return 1
                    owner, snapshot = witnessed
                    if owner != tag or not int(begun) <= snapshot["seen_at"] <= ended:
                        return 1
                    if not same_login(layout, baseline, tag):
                        return 1
                    return 0 if attempt.confirm(tag, snapshot) else 1
        finally:
            if state is not None:
                guard_launch.forget(state)
    return result


if __name__ == "__main__":
    CALLER_UMASK = os.umask(0o077)
    try:
        sys.exit(exit_status(main(sys.argv[1:])))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError, RuntimeError) as error:
        guard.report(error)
        sys.exit(1)
    except KeyboardInterrupt:
        print(guard.styled("codex-as: cancelled; credentials preserved.", "33", 2), file=sys.stderr)
        sys.exit(130)
