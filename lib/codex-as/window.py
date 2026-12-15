"""Codex window timing and per-login duplicate suppression."""

import fcntl
import importlib.util
import os
from pathlib import Path
import stat


spec = importlib.util.spec_from_file_location("codex_as_window_usage",
                                              Path(os.path.realpath(__file__)).with_name("usage.py"))
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)

MINUTES = {300: "five_hour", 10080: "weekly"}
SECONDS = {name: minutes * 60 for minutes, name in MINUTES.items()}
DELAY = 15


def read_resets(snapshot, now):
    """Observed resets by length, after the caller has checked the snapshot's owner."""
    if snapshot is None or snapshot == {}:
        return {}
    seen = snapshot.get("seen_at") if isinstance(snapshot, dict) else None
    if type(seen) is not int or not 0 < seen < usage.LAST or seen > now + usage.SLACK:
        raise ValueError("invalid Codex usage timestamp")
    resets = {}
    for key in ("primary", "secondary"):
        try:
            slot = usage.window(snapshot.get(key))
        except ValueError:
            raise ValueError("invalid Codex usage window") from None
        if not slot or slot["window_minutes"] not in MINUTES:
            continue
        name = MINUTES[slot["window_minutes"]]
        reset = slot["resets_at"]
        if name in resets:
            raise ValueError("duplicate Codex usage window")
        if reset is not None and not seen <= reset <= seen + SECONDS[name] + usage.SLACK:
            raise ValueError("implausible Codex reset time")
        resets[name] = reset
    return {name: reset for name, reset in resets.items() if reset is not None}


def _new(name, reset, attempted):
    return name not in attempted or reset > attempted[name] + usage.TOLERANCE


def next_start(enabled, resets, attempted, now):
    """Earliest pending trigger and the expired windows a single request can start now."""
    pending = {name: reset for name, reset in resets.items()
               if name in enabled and now < reset + SECONDS[name] and _new(name, reset, attempted)}
    if not pending:
        return None, {}
    trigger = min(pending.values()) + DELAY
    if now < trigger:
        return trigger, {}
    # One request also starts windows that expired during the delay.
    return trigger, {name: reset for name, reset in pending.items() if reset <= now}


def confirmed(due, resets, now):
    """The caller checks freshness and ownership. Each due window needs a new future reset."""
    return bool(due) and all(name in resets and resets[name] > now and _new(name, resets[name], due)
                             for name in due)


def _path(directory, tag):
    if not isinstance(tag, str) or not usage.OWNER.fullmatch(tag):
        raise ValueError("invalid Codex login tag")
    directory = Path(directory)
    info = directory.lstat()
    if (not directory.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("expected an owned, real 0700 guard directory")
    return directory / f"codex-window-{tag}.json"


def _validated(values):
    if not isinstance(values, dict) or not values or any(
            name not in SECONDS or type(reset) is not int or not 0 < reset < usage.LAST
            for name, reset in values.items()):
        raise ValueError("invalid Codex window attempts")
    return values


def _read(metadata, path, tag):
    try:
        record = metadata.read(path)
    except ValueError:
        # Metadata diagnostics name the file, which contains the login tag.
        raise ValueError("unsafe or unreadable Codex window attempt record") from None
    if record is None:
        return {}
    if set(record) != {"owner", "attempted"} or record["owner"] != tag:
        raise ValueError("invalid Codex window attempt record")
    return _validated(record["attempted"])


def attempts(metadata, directory, tag):
    """Read the latest reset attempted for each length by this login, across aliases."""
    return _read(metadata, _path(directory, tag), tag)


def claim(metadata, directory, tag, due):
    """Grant one start only after recording every due reset. Keep attempts even if the start fails."""
    if not due:
        return False
    _validated(due)
    path = _path(directory, tag)
    # metadata.write replaces the JSON inode. Lock its stable sibling only across the update.
    fd = os.open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("unsafe Codex window lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        prior = _read(metadata, path, tag)
        if not all(_new(name, reset, prior) for name, reset in due.items()):
            return False
        return metadata.write(path, {"owner": tag, "attempted": prior | due})
    finally:
        os.close(fd)
