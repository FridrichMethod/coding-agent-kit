"""Use one local plan for previews and batches of guarded Codex window starts."""

from contextlib import ExitStack
from datetime import datetime, timezone
import signal
import subprocess
import sys


def _read(snapshot):
    try:
        return snapshot()
    except (OSError, ValueError):
        print("codex-as: cannot read the window plan", file=sys.stderr)
        return None


def _start(launcher, names, *, quiet):
    """Start all due accounts before waiting. Each launcher supervises its own native request."""
    children = {}
    interrupted = None

    def cancel(signum, frame):
        nonlocal interrupted
        if interrupted is None:
            interrupted = signum
            for child in children.values():
                child.terminate()

    with ExitStack() as stack:
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM, signal.SIGQUIT):
            if signal.getsignal(sig) is not signal.SIG_IGN:  # as nohup leaves SIGHUP
                previous = signal.signal(sig, cancel)
                stack.callback(signal.signal, sig, previous)
        for name in names:
            if interrupted:
                break
            try:
                child = subprocess.Popen([launcher, "--windows", "--now", name], stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL if quiet else None)
            except OSError:
                continue
            # Exiting the stack reaps every child before restoring the previous handlers.
            stack.enter_context(child)
            children[name] = child
            if interrupted:  # cancellation during Popen
                child.terminate()
    if interrupted:
        raise SystemExit(128 + interrupted)
    failed = [name for name in names if name not in children or children[name].returncode]
    for name in failed:
        print(f"codex-as: {name}: window start failed", file=sys.stderr)
    return bool(failed)


def reconcile(snapshot, launcher, *, mode):
    """Return (next timestamp or None, partial failure), or None only if the first query failed."""
    initial = _read(snapshot)
    if initial is None:
        return None
    if mode is None:
        for name, row in initial.items():
            state, at = row["state"], row["next_at"]
            when = datetime.fromtimestamp(at, timezone.utc).strftime(" %Y-%m-%dT%H:%M:%SZ") if at else ""
            cost = " (one request would consume quota)" if state == "due" else ""
            print(f"codex-as: {name}: {state}{when}{cost}")

    plan = initial
    failed = False
    starts = [name for name, row in initial.items() if mode in ("--now", "--event") and row["state"] == "due"]
    if starts:
        failed = _start(launcher, starts, quiet=mode == "--event")
        refreshed = _read(snapshot)
        if refreshed is None:
            failed = True  # Preserve the other accounts' original deadlines.
        else:
            plan = refreshed
    errors = {name: row["state"] for rows in (initial, plan) for name, row in rows.items()
              if row["state"] in ("error", "unavailable")}
    if mode is not None:
        for name, state in errors.items():
            print(f"codex-as: {name}: {state}", file=sys.stderr)
    # A failed start that still shows as due must not create an immediate retry loop.
    deadlines = (row["next_at"] for name, row in plan.items()
                 if row["next_at"] is not None and not (row["state"] == "due" and name in starts))
    return min(deadlines, default=None), failed or bool(errors)
