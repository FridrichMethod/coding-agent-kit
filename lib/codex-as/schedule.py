"""Optional Linux user timer for configured Codex windows. One decision per event."""

from datetime import datetime, timezone
from functools import partial
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from types import ModuleType


settings: ModuleType  # Supplied by launch.window_module before loading this file.
WATCH = "coding-agent-kit-codex-windows.path"
ALARM = "coding-agent-kit-codex-alarm.timer"
EVENTS = ".local/state/coding-agent-kit/guard/window-events"
OWNER = "# Managed by codex-as --windows\n"
RECOVERY = b"# One retry after a failed plan query\n"
# Follow the installed launcher across managed releases. The manager may have
# inherited a different configuration or data directory from a desktop session.
PATH = "%h/.local/bin:/usr/local/bin:/usr/bin:/bin"
ENVIRONMENT = f"""Environment="PATH={PATH}"
Environment="XDG_CONFIG_HOME=%h/.config" "XDG_STATE_HOME=%h/.local/state"
Environment="CODING_AGENT_KIT_CONFIG=%h/.config/coding-agent-kit/config.toml"
UMask=0077"""
UNITS = {
    WATCH: OWNER + f"""[Unit]
Description=Watch for changed Codex window times
Wants=coding-agent-kit-codex-windows.service coding-agent-kit-codex-alarm.path {ALARM}

[Path]
PathExists=%h/{EVENTS}/pending

[Install]
WantedBy=default.target
""",
    # Keep watching the policy even while the planner is waiting for Codex.
    "coding-agent-kit-codex-alarm.path": f"""[Unit]
Description=Notify the Codex planner of configuration changes
PartOf={WATCH}

[Path]
PathChanged=%h/.config/coding-agent-kit/config.toml
""",
    "coding-agent-kit-codex-windows.service": f"""[Unit]
Description=Check due Codex accounts and select the next alarm
PartOf={WATCH}

[Service]
Type=oneshot
{ENVIRONMENT}
TimeoutStartSec=300
ExecStart=/bin/bash "%h/.local/bin/codex-as" --window-event
""",
    ALARM: f"""[Unit]
Description=Wake at the next Codex deadline or on a clock change
PartOf={WATCH}

[Timer]
OnClockChange=yes
AccuracySec=1s
""",
    # Activating a running oneshot is a no-op. Leave a marker for the path unit instead.
    "coding-agent-kit-codex-alarm.service": f"""[Unit]
Description=Notify the Codex window planner
PartOf={WATCH}

[Service]
Type=oneshot
{ENVIRONMENT}
ExecStart=/bin/bash "%h/.local/bin/codex-as" --window-signal
""",
}


def control(home, *args):
    try:
        result = subprocess.run(["/usr/bin/systemctl", "--user", *args], stdin=subprocess.DEVNULL,
                                env=dict(os.environ, XDG_CONFIG_HOME=str(home / ".config"), TZ="UTC", LC_ALL="C"),
                                text=True, stdout=subprocess.PIPE if args[0] == "show" else None, timeout=10)
        if args[0] == "is-active" and result.returncode in (3, 4):
            return False
        result.check_returncode()
    except (OSError, subprocess.SubprocessError) as error:
        raise OSError(f"systemctl --user {args[0]} failed") from error
    return result.stdout if args[0] == "show" else True


def directory(path, *, private=False):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError(f"unsafe directory {path}: not a real directory of yours.")
    if private and stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError(f"unsafe directory {path}: its mode must be 0700.")
    if reason := settings.unsafe(info, path):  # the rule for the configuration file's directories
        raise ValueError(f"unsafe directory {path}: {reason}")
    return path


def child(parent, name):
    path = parent / name
    path.mkdir(mode=0o700, exist_ok=True)
    return directory(path)


def contents(path):
    """Only inspect a small, local, unshared regular file. Never adopt an existing link."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
            or info.st_mode & 0o022 or info.st_size > 4096):
        raise ValueError(f"unsafe file {path}")
    return path.read_bytes()


def signal_event(events):
    """Coalesce with any notification the kit has already published."""
    marker = directory(events, private=True) / "pending"
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        return
    os.close(fd)


def check_marker(events, *, consume=False):
    marker = directory(events, private=True) / "pending"
    data = contents(marker)
    if data is not None:
        if data:
            raise ValueError("unexpected data in the window change marker")
        if consume:
            marker.unlink()


def unit_files(home):
    folder = child(child(directory(home / ".config"), "systemd"), "user")
    missing = {}
    for name, text in UNITS.items():
        path = folder / name
        current = contents(path)
        if current is None:
            missing[path] = text
        elif current != text.encode("ascii"):
            raise ValueError(f"review existing unit {path} before continuing")
    return missing


def runtime_dir():
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    if not runtime.is_absolute():
        raise ValueError("a user session with XDG_RUNTIME_DIR is required")
    return directory(runtime, private=True)


def calendar(home, *, stopping=False):
    folder = child(child(runtime_dir(), "systemd"), "user")
    dropins = child(folder, ALARM + ".d")
    # A same-named persistent drop-in takes precedence over a runtime one.
    if not stopping:
        persistent = home / ".config/systemd/user" / dropins.name
        if (persistent.is_symlink() or any(persistent.glob("*.conf"))
                or any(p.name != "next.conf" for p in dropins.glob("*.conf"))):
            raise ValueError(f"review conflicting drop-ins for {ALARM}")
    return dropins / "next.conf"


def publish(path, data):
    if data is None:
        path.unlink(missing_ok=True)
        return
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def read_calendar(path):
    old = contents(path)
    if old is not None and not re.fullmatch(rb"\[Timer\]\nOnCalendar=@[1-9][0-9]*\n", old.removeprefix(RECOVERY)):
        raise ValueError(f"review existing timer settings {path} before continuing")
    return old


def loaded(manager, target):
    """Ask the manager for the loaded time, even when the drop-in already matches."""
    state = manager("show", "--all", "-p", "NeedDaemonReload", "-p", "SubState", "-p", "NextElapseUSecRealtime", ALARM)
    fields = dict(line.split("=", 1) for line in state.splitlines() if "=" in line)
    if fields.get("SubState") != "waiting" or fields.get("NeedDaemonReload") != "no":
        return False
    when = fields.get("NextElapseUSecRealtime")
    if target is None:
        return when in ("", "n/a")
    stamp = datetime.fromtimestamp(target, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return bool(when and when.endswith(stamp))


def arm(path, target, manager, clock, *, recovery=False):
    """Retry only timer delivery. Never repeat the account decision or a submitted prompt."""
    new = f"[Timer]\nOnCalendar=@{target}\n".encode("ascii") if target is not None else None
    if recovery:
        new = RECOVERY + new
    changed = read_calendar(path) != new
    if changed:
        publish(path, new)
    for attempt in range(2):
        try:
            if not changed and not attempt and loaded(manager, target):
                return
            manager("daemon-reload")
            manager("restart", ALARM)
            # An alarm crossed during a reload is handed back to the path watch.
            if (target is not None and target <= clock()) or loaded(manager, target):
                return
        except OSError:
            pass
        if not attempt:
            time.sleep(1)
    raise ValueError("could not verify the next timer after two tries. Check codex-as --windows --status.")


def status(manager, clock):
    if not manager("is-active", "--quiet", WATCH):
        print("Window schedule inactive")
        return 0
    current = read_calendar(runtime_dir() / "systemd/user" / (ALARM + ".d") / "next.conf")
    target = int(current.split(b"@")[1]) if current else None
    if (target is not None and target <= clock()) or not loaded(manager, target):
        raise ValueError("window watch active but timer not ready. Check systemctl --user status " + ALARM)
    label = "recovery" if current and current.startswith(RECOVERY) else "next check"
    print("Window schedule active, " + (label + " " + datetime.fromtimestamp(target, timezone.utc).isoformat()
                                      if target else "no known target"))
    return 0


def command(home, mode, reconcile, manager=None, clock=time.time):
    manager = manager or partial(control, home)
    events = home / EVENTS
    watch_file = home / ".config/systemd/user" / WATCH
    if mode == "--signal":
        signal_event(events)
        return 0
    if mode == "--status":
        return status(manager, clock)
    if mode == "--enable":
        if reconcile("--plan") is None:
            return 1
        # The private service calls use SYSTEMD_EXEC_PID, available since systemd 248.
        version = re.match(r"\d+", manager("show", "-p", "Version", "--value"))
        if not version or int(version[0]) < 248:
            raise ValueError("window scheduling requires systemd 248 or newer.")
        read_calendar(calendar(home))
        missing = unit_files(home)
        was_active = manager("is-active", "--quiet", WATCH)
        if was_active and watch_file in missing:
            raise ValueError(f"an unmanaged {WATCH} is active")
        directory(events.parent, private=True)
        events.mkdir(mode=0o700, exist_ok=True)
        check_marker(events)
        for path, text in missing.items():
            with path.open("x", encoding="ascii") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(text)
        manager("enable", "--now", WATCH)  # enable already reloads the manager
        if was_active:
            signal_event(events)
        return 0
    if mode == "--disable":
        # Stopping delivery must not depend on an updated kit or auxiliary unit templates.
        watch = contents(watch_file)
        if watch is None:
            if manager("is-active", "--quiet", WATCH):
                raise ValueError(f"watch definition missing but still active. Review systemctl --user stop {WATCH}")
            return 0
        if not watch.startswith(OWNER.encode("ascii")):
            raise ValueError(f"refusing to disable an unrelated {WATCH}")
        manager("disable", "--now", WATCH)
        if events.exists():
            check_marker(events, consume=True)
            events.rmdir()
        path = calendar(home, stopping=True)
        if read_calendar(path) is not None:
            path.unlink()
            manager("daemon-reload")
        return 0
    if mode != "--event":
        raise ValueError("unknown window scheduling option")
    if not manager("is-active", "--quiet", WATCH):
        return 0
    # Never clear the marker on exit. A write during the request must survive for the next pass.
    try:
        check_marker(events, consume=True)
        if not (contents(watch_file) or b"").startswith(OWNER.encode("ascii")):
            raise ValueError(f"missing or foreign watch definition {WATCH}")
    except (ValueError, OSError):
        # Do not let an unreadable PathExists marker trigger a tight loop.
        manager("--no-block", "stop", WATCH)
        raise
    path = calendar(home)
    previous = read_calendar(path)
    result = reconcile("--event")
    if result is None:
        # Only an initial query failure can get a recovery check. Keep a live deadline
        # or an exhausted retry. The flag travels with the date, even through reloads.
        now = int(clock())
        if previous is None or (not previous.startswith(RECOVERY) and int(previous.split(b"@")[1]) <= now):
            arm(path, now + 90, manager, clock, recovery=True)
        return 1
    target, failed = result
    # A successful query supersedes its recovery, even if a subsequent launch failed.
    if target is not None or not failed or (previous or b"").startswith(RECOVERY):
        arm(path, target, manager, clock)
    if target is not None and target <= clock():
        # systemd skips calendar dates in the past, including one crossed during daemon-reload.
        signal_event(events)
    return int(failed)
