"""Window batches use in-process snapshots and only launch guarded starts for due accounts."""

import io
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[1] / "lib/codex-as/batch.py"
reconcile = runpy.run_path(str(SOURCE))["reconcile"]


def setUpModule():
    """A suite started by nohup or as a background job inherits ignored signals, which codex-as leaves ignored.
    With a handler that does nothing they still cannot end the suite, and its children start with the default."""
    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT):
        if signal.getsignal(signum) is signal.SIG_IGN:
            signal.signal(signum, lambda *_: None)


def plan(**rows):
    return {name: {"state": state, "next_at": at} for name, (state, at) in rows.items()}


class WindowBatch(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="codex batch "))).resolve()
        self.launcher = home / "codex-as"
        self.env = self.enterContext(patch.dict(os.environ, {"HOME": str(home), "PATH": "/usr/bin:/bin"},
                                                clear=True))
        self.output = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.errors = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))

    def test_offline_preview_reports_every_state_and_only_due_can_spend(self):
        snapshot = Mock(return_value=plan(work=("due", 1), away=("waiting", 10), paused=("blocked", 5),
                                          idle=("idle", None), missing=("unavailable", None), bad=("error", None)))
        with patch.object(subprocess, "Popen", side_effect=self.fail):
            self.assertEqual(reconcile(snapshot, self.launcher, mode=None), (1, True))
        snapshot.assert_called_once_with()
        rows = self.output.getvalue().splitlines()
        self.assertEqual(len(rows), 6)
        for name, row in snapshot.return_value.items():
            line, = (entry for entry in rows if f": {name}: " in entry)
            self.assertIn(row["state"], line)
            self.assertEqual("quota" in line, name == "work")
            self.assertEqual("1970-01-01T00:00:" in line, row["next_at"] is not None)
        self.assertIn("1970-01-01T00:00:01Z", rows[0])

    def test_plan_is_silent_and_an_empty_batch_needs_no_launch_or_refresh(self):
        with patch.object(subprocess, "Popen", side_effect=self.fail):
            self.assertEqual(reconcile(lambda: plan(x=("due", 1)), self.launcher, mode="--plan"), (1, False))
            for mode in ("--now", "--event"):
                snapshot = Mock(return_value={})
                self.assertEqual(reconcile(snapshot, self.launcher, mode=mode), (None, False))
                snapshot.assert_called_once_with()
        self.assertEqual(self.output.getvalue() + self.errors.getvalue(), "")

    def test_unreadable_initial_snapshot_does_not_start_or_leak_details(self):
        with patch.object(subprocess, "Popen", side_effect=self.fail):
            for error in (ValueError, OSError):
                snapshot = Mock(side_effect=error("private"))
                self.assertIsNone(reconcile(snapshot, self.launcher, mode="--event"))
                snapshot.assert_called_once_with()
        self.assertEqual(len(self.errors.getvalue().splitlines()), 2)
        self.assertNotIn("private", self.errors.getvalue())

    def test_only_due_starts_then_refresh_keeps_new_deadlines_and_skips_still_due(self):
        for mode in ("--now", "--event"):
            snapshot = Mock(side_effect=[plan(a=("due", 1), b=("waiting", 20), c=("blocked", 40),
                                             d=("idle", None), e=("error", None)),
                                         plan(a=("due", 1), b=("due", 20), f=("unavailable", None))])
            with patch.object(subprocess, "Popen") as start:
                start.return_value.returncode = 0
                self.assertEqual(reconcile(snapshot, self.launcher, mode=mode), (20, True))
            self.assertEqual(snapshot.call_count, 2)
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0], [self.launcher, "--windows", "--now", "a"])
            self.assertEqual(start.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(start.call_args.kwargs.get("stdout"), subprocess.DEVNULL if mode == "--event" else None)
            self.assertIsNone(start.call_args.kwargs.get("stderr"), "the journal needs the reason of a failed start")
            for name in ("e", "f"):
                self.assertIn(f": {name}:", self.errors.getvalue())

    def test_failure_to_start_or_refresh_preserves_other_deadlines(self):
        snapshot = Mock(side_effect=[plan(a=("due", 1), b=("due", 2), c=("blocked", 40), d=("waiting", 50)),
                                     ValueError("private")])
        with patch.object(subprocess, "Popen", side_effect=OSError("private")) as start:
            self.assertEqual(reconcile(snapshot, self.launcher, mode="--event"), (40, True))
        self.assertEqual(start.call_count, 2)
        self.assertEqual(snapshot.call_count, 2)
        self.assertNotIn("private", self.errors.getvalue())
        for name in ("a", "b"):
            self.assertIn(f": {name}:", self.errors.getvalue())

    def test_one_failed_child_preserves_a_siblings_new_deadline(self):
        snapshot = Mock(side_effect=[plan(a=("due", 1), b=("due", 2)), plan(a=("due", 1), b=("waiting", 99))])
        self.launcher.write_text("#!/bin/sh\n[ \"$3\" = b ]\n")
        self.launcher.chmod(0o700)
        self.assertEqual(reconcile(snapshot, self.launcher, mode="--event"), (99, True))
        self.assertIn(": a:", self.errors.getvalue())
        self.assertNotIn(": b:", self.errors.getvalue())

    def test_successful_refresh_can_clear_all_deadlines(self):
        snapshot = Mock(side_effect=[plan(a=("due", 1), b=("waiting", 2)), {}])
        with patch.object(subprocess, "Popen") as start:
            start.return_value.returncode = 0
            self.assertEqual(reconcile(snapshot, self.launcher, mode="--event"), (None, False))
            start.assert_called_once()
        self.assertEqual(self.errors.getvalue(), "")

    def test_concurrent_starts_are_cancelled_and_reaped_before_batch_exit(self):
        self.launcher.write_text("""#!/bin/bash
[[ $# == 3 && $1 == --windows && $2 == --now ]] || exit 98
trap 'touch "$HOME/done-$3"; exit 0' TERM
touch "$HOME/ready-$3"
while :; do sleep 0.03; done
""")
        self.launcher.chmod(0o700)
        script = """import runpy, signal, sys
if sys.argv[3:]:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
reconcile = runpy.run_path(sys.argv[1])["reconcile"]
reconcile(lambda: {n: {"state": "due", "next_at": 1} for n in ("a", "b")}, sys.argv[2], mode="--now")
"""
        home = self.launcher.parent
        for signum, nohup in ((signal.SIGTERM, []), (signal.SIGINT, []), (signal.SIGHUP, []), (signal.SIGTERM, ["nohup"])):
            with self.subTest(signum=signum, nohup=nohup), subprocess.Popen(
                    [sys.executable, "-I", "-B", "-S", "-c", script, SOURCE, self.launcher, *nohup],
                    cwd=home, env=self.env, start_new_session=True, stdin=subprocess.DEVNULL) as run:
                try:
                    limit = time.monotonic() + 10
                    while len(list(home.glob("ready-*"))) < 2 and run.poll() is None and time.monotonic() < limit:
                        time.sleep(0.01)
                    self.assertEqual(len(list(home.glob("ready-*"))), 2)
                    if nohup:
                        run.send_signal(signal.SIGHUP)  # changes nothing: the exit is the other signal's
                    run.send_signal(signum)
                    self.assertEqual(run.wait(timeout=5), 128 + signum)
                    self.assertEqual(len(list(home.glob("done-*"))), 2)
                finally:
                    try:
                        os.killpg(run.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    for marker in (*home.glob("ready-*"), *home.glob("done-*")):
                        marker.unlink()
