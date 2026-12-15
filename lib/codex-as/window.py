"""Codex window timing and per-login duplicate suppression."""

from dataclasses import dataclass, field
import fcntl
import importlib.util
import os
from pathlib import Path
import stat
import time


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


def recheck(enabled, resets, attempted, blockers):
    """The first still-usable target once every current reserve can clear."""
    releases = [status.resets_at for status in blockers]
    if not releases or None in releases:
        return None
    ready = max(releases) + DELAY
    trigger, _ = next_start(enabled, resets, attempted, ready)
    return max(ready, trigger) if trigger is not None else None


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


@dataclass(frozen=True)
class Plan:
    state: str
    note: str = ""
    next_at: int | None = None
    due: dict = field(default_factory=dict)


def plan_accounts(config, enrolled, metadata, reserve):
    """One offline snapshot. Only account labels, states and absolute times leave the planner."""
    now = time.time()
    accounts = {}
    for name, enabled in config.window_start:
        if not enabled:
            continue
        if name not in enrolled:
            plan = Plan("unavailable")
        else:
            try:
                plan = Start(config, name, metadata, reserve).plan(now, schedule=True)
            except (OSError, ValueError):
                plan = Plan("error")
        accounts[name] = {"state": plan.state, "next_at": plan.next_at}
    return {"version": 1, "accounts": accounts}


class Start:
    """One check of one account. Only a due, unclaimed reset reaches the guarded launcher."""

    def __init__(self, config, account, metadata, reserve):
        self.config, self.account = config, account
        self.metadata, self.reserve = metadata, reserve
        self.enabled = config.start_windows(account)
        self.policy = reserve.resolve("codex-as", account, reserve.Overrides(), config.usage_reserve)
        self.owner = None
        self.due = {}

    def labels(self, windows):
        return ", ".join(self.reserve.LABELS[name] for name in windows)

    def snapshot(self):
        """Use only the guard's login-bound usage, including updates from an open session."""
        try:
            self.directory = self.metadata.directory(self.config, name="guard", check=True)
        except FileNotFoundError:
            return None
        record = self.metadata.read(self.directory / f"codex-usage-{self.account}.json")
        if record is None:
            return None
        owner = record.get("owner")
        if not isinstance(owner, str) or not usage.OWNER.fullmatch(owner) or self.owner not in (None, owner):
            raise ValueError(f"{self.account}: missing or changed login in guarded usage.")
        self.owner = owner
        return record.get("usage")

    def plan(self, now, *, schedule=False):
        """Next check, windows available now, and an offline explanation for --dry-run."""
        if not self.enabled:
            return Plan("idle", "disabled")
        if self.policy.off:
            raise ValueError(f"{self.account}: configure a usage reserve before starting a window.")
        sample = self.snapshot()
        resets = read_resets(sample, now)
        if resets.keys().isdisjoint(self.enabled):
            return Plan("idle", f"no guarded reset for {self.labels(self.enabled)}. Run codex-as {self.account} first.")
        prior = attempts(self.metadata, self.directory, self.owner)
        trigger, due = next_start(self.enabled, resets, prior, now)
        if trigger is None:
            return Plan("idle", "already attempted or stale. Use a normal guarded session for a fresh reading.")
        reserves = self.policy.enabled()
        # A missing reset cannot trigger a start, but its usage still counts as current.
        readings = [self.reserve.Reading(MINUTES[slot["window_minutes"]], slot["used_percent"], slot.get("resets_at"))
                    for slot in (sample.get("primary"), sample.get("secondary"))
                    if slot and slot.get("window_minutes") in MINUTES]
        if any(reserves.get(reading.window) == 100 for reading in readings):
            return Plan("blocked", "a 100% reserve prevents an unattended request")
        # A scheduler needs to know about blockers even before the trigger. A manual start can
        # still wait briefly for the trigger and check the reserves then.
        if due or schedule:
            decision = self.reserve.decide(reserves, readings, now)
            if not decision.allow:
                return Plan("blocked", "waiting for the other window's reserve to clear",
                            recheck(self.enabled, resets, prior, decision.windows))
        if not due:
            note = f"{self.labels(self.enabled)} enabled. Next target at {self.reserve.timestamp(trigger)}."
            return Plan("waiting", note, trigger)
        return Plan("due", f"{self.labels(due)} due. One request would use quota.", trigger, due)

    def run(self, request, *, dry_run):
        now = time.time()
        plan = self.plan(now)
        if dry_run:
            print(f"codex-as: {self.account}: {plan.note}")
            return 0
        if plan.state == "waiting" and 0 < plan.next_at - now <= 60:
            time.sleep(plan.next_at - now)
            plan = self.plan(time.time())
        if not plan.due:
            return 0
        result = request(self.config, self.account, self)
        if result > 0:
            raise ValueError(f"{self.account}: window start unconfirmed. Check guarded usage before continuing.")
        return result

    def claim(self, tag):
        """Called after native preflight. Recheck the login and usage immediately before reserving this try."""
        if tag != self.owner:
            raise ValueError(f"{self.account}: guarded usage belongs to another login.")
        due = self.plan(time.time()).due
        if not claim(self.metadata, self.directory, tag, due):
            return False
        self.due = due
        return True

    def confirm(self, tag, snapshot):
        """Require both this run's witnessed reply and a corresponding future reading on disk."""
        now = time.time()
        resets = read_resets(snapshot, now)
        if tag != self.owner or not confirmed(self.due, resets, now):
            return False
        stored = read_resets(self.snapshot(), now)
        if not confirmed(self.due, stored, now):
            return False
        if any(abs(stored[name] - resets[name]) > usage.TOLERANCE for name in self.due):
            return False
        times = ", ".join(f"{self.reserve.LABELS[name]} reset at {self.reserve.timestamp(resets[name])}" for name in self.due)
        print(f"codex-as: {self.account}: confirmed {times}")
        return True
