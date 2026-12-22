"""Use the same isolated account and native stand-in as the Codex guard tests."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_codex_guard as fixture
from test_config import snapshot


RESERVES = "[usage_reserve]\nfive_hour = 10\nweekly = 10\n"
WEEKLY = "[window_start.A]\nweekly = true\n"


def slot(minutes, reset, used=1):
    return {"window_minutes": minutes, "resets_at": reset, "used_percent": used}


class WindowStart(unittest.TestCase):
    def setUp(self):
        self.kit = fixture.GuardedLaunch()
        self.addCleanup(self.kit.doCleanups)
        self.kit.setUp()
        self.kit.configure(RESERVES + WEEKLY)
        self.now = int(time.time())
        self.path = self.kit.guard_dir / "codex-usage-A.json"

    def reading(self, primary, secondary=None, owner=fixture.TAG, *, seen_at=None, account="A"):
        seen = self.now - 100 if seen_at is None else seen_at
        data = {"owner": owner, "usage": {"seen_at": seen, "primary": primary, "secondary": secondary},
                "launch": f"codex-as-{account}-1-1700000000", "rollout": "2026/10/15/rollout-2026-10-15T03-00-00-"
                + fixture.THREAD + ".jsonl"}
        self.kit.seed(self.kit.guard_dir / f"codex-usage-{account}.json", data)

    def window_config(self):
        window = fixture.launch.window_module("window")
        with patch.dict(os.environ, self.kit.env, clear=True):
            return window, fixture.settings.load()

    def reply(self, primary, secondary=None):
        lines = fixture.literal_turn(fixture.TURN_1, fixture.THREAD, 1.0, calls=0)
        limits = lines[-2]["payload"]["rate_limits"]
        limits.update(primary=primary, secondary=secondary)
        return {"FAKE_ROLLOUTS": json.dumps([{"thread": fixture.THREAD, "creator": [fixture.USER, fixture.WORKSPACE],
                                             "lines": lines}])}

    def check(self, *, preview=False, env=None, code=0, ran=False):
        args = ("--windows", "A") if preview else ("--windows", "--now", "A")
        result = self.kit.run_codex(*args, env=env)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(self.kit.record.exists(), ran, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("alice@example.com", result.stdout + result.stderr)
        self.assertNotIn(fixture.TAG, result.stdout + result.stderr)
        return result

    def assert_plan(self, **expected):
        before = snapshot(self.kit.home)
        guard = fixture.launch.guard
        with (patch.dict(os.environ, self.kit.env, clear=True),
              patch.object(time, "time", return_value=self.now) as clock,
              patch.object(time, "sleep", side_effect=self.fail),
              patch.object(guard, "credential", side_effect=self.fail),
              patch.object(guard, "accounts", wraps=guard.accounts) as names,
              patch.object(fixture.launch, "launch_account", side_effect=self.fail),
              redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors):
            self.assertEqual(fixture.launch.main(["--windows", "--json"]), 0)
        clock.assert_called_once_with()
        names.assert_called_once_with(self.kit.home / ".secrets")
        self.assertEqual(snapshot(self.kit.home), before)
        self.assertEqual(errors.getvalue(), "")
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        plan = json.loads(output.getvalue())
        self.assertEqual(plan, {"version": 1, "accounts": {
            name: {"state": state, "next_at": target} for name, (state, target) in expected.items()}})
        self.assertEqual(list(plan["accounts"]), sorted(expected))
        for item in plan["accounts"].values():
            if item["next_at"] is not None:
                self.assertIs(type(item["next_at"]), int)

    def test_window_plan_exact_command_and_global_errors(self):
        def invoke(*args, code=1):
            result = subprocess.run([sys.executable, "-I", "-B", "-S", self.kit.kit / "lib/codex-as/launch.py", *args],
                                    env=self.kit.env, cwd=self.kit.cwd, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertFalse(self.kit.record.exists())
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn("private-argument", result.stderr)
            if code:
                self.assertEqual(result.stdout, "")
            return result.stdout

        self.kit.configure("[window_start.A]\nweekly = false\n")
        self.assertEqual(json.loads(invoke("--windows", "--json", code=0)), {"version": 1, "accounts": {}})
        invoke("--windows", "--json", "private-argument")
        invoke("--windows", "--json=private-argument")
        invoke("--reserve-weekly", "off", "--windows", "--json")
        invoke("--window-plan")
        invoke("--start-window", "A")
        invoke("--windows", "--dry-run")
        self.kit.configure("[window_start.A]\nweekly = 1\n")
        invoke("--windows", "--json")
        self.kit.configure(RESERVES + WEEKLY)
        (self.kit.kit / "lib/codex-as/window.py").unlink()
        invoke("--windows", "--json")

    def test_window_plan_one_offline_snapshot_of_only_enabled_names_isolates_errors(self):
        names = ("A", "future", "broken", "unsafe", "unseeded", "unprotected", "missing")
        self.kit.configure(RESERVES + '[usage_reserve.codex_accounts.unprotected]\nfive_hour = "off"\nweekly = "off"\n'
                           + "".join(f"[window_start.{name}]\nweekly = true\n" for name in reversed(names))
                           + "[window_start.disabled]\nweekly = false\n")
        for name in (*names[:-1], "disabled", "extra"):
            self.kit.credential(name, fixture.USER, fixture.WORKSPACE).write_text("not a login")
        self.reading(slot(10080, self.now - 15))
        self.reading(slot(10080, self.now + 1), account="future")
        self.reading(slot(10080, self.now - 60), account="missing")
        self.reading(slot(10080, self.now - 60), owner=fixture.TAG_B, account="broken")
        self.kit.seed(self.kit.guard_dir / f"codex-window-{fixture.TAG_B}.json", {"private": "malformed"})
        self.reading(slot(10080, self.now - 60), account="unsafe")
        (self.kit.guard_dir / "codex-usage-unsafe.json").chmod(0o644)
        self.assert_plan(A=("due", self.now), future=("waiting", self.now + 16), broken=("error", None),
                         unsafe=("error", None), unprotected=("error", None), unseeded=("idle", None),
                         missing=("unavailable", None))

    def test_missing_enrollment_cannot_look_due_in_a_named_check(self):
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60))
        (self.kit.home / ".secrets/codex-A.json").unlink()
        before = snapshot(self.kit.home)
        self.assert_plan(A=("unavailable", None))
        for preview in (True, False):
            result = self.check(preview=preview, code=1)
            self.assertIn("A: unavailable", result.stderr)
            self.assertFalse(result.stdout)
        self.assertEqual(snapshot(self.kit.home), before)

    def test_window_plan_stale_and_claimed_resets_and_one_trigger_for_both_windows(self):
        self.kit.configure(RESERVES + WEEKLY + "five_hour = true\n")
        self.assert_plan(A=("idle", None))
        self.reading(slot(300, self.now - 18000), seen_at=self.now - 18001)
        self.assert_plan(A=("idle", None))
        self.reading(slot(300, self.now - 60), slot(10080, self.now - 1))
        self.assert_plan(A=("due", self.now - 45))
        self.kit.seed(self.kit.guard_dir / f"codex-window-{fixture.TAG}.json",
                      {"owner": fixture.TAG, "attempted": {"five_hour": self.now - 60, "weekly": self.now - 121}})
        self.assert_plan(A=("idle", None))
        self.reading(slot(300, self.now - 60), slot(10080, self.now))
        self.assert_plan(A=("waiting", self.now + 15))

    def test_public_plan_after_a_guarded_start_uses_the_new_reset_and_leaves_the_event_for_the_consumer(self):
        self.kit.trusted()
        events = self.kit.guard_dir / "window-events"
        events.mkdir(mode=0o700)
        self.reading(slot(10080, self.now - 60))

        def public_plan():
            result = self.kit.run_codex("--windows", "--json")
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertFalse(self.kit.record.exists())
            return json.loads(result.stdout)["accounts"]["A"]

        self.assertEqual(public_plan(), {"state": "due", "next_at": self.now - 45})
        self.assertEqual(list(events.iterdir()), [])
        self.check(env=self.reply(slot(10080, self.now + 604800)), ran=True)
        self.assertEqual(public_plan(), {"state": "waiting", "next_at": self.now + 604815})
        self.assertEqual((events / "pending").read_bytes(), b"")

    def test_window_plan_waits_for_every_reserve_and_keeps_only_pending_targets_at_release(self):
        weekly = slot(10080, self.now - 60)
        self.reading(weekly, slot(300, self.now + 10, 90))
        self.assert_plan(A=("blocked", self.now + 25))
        window, config = self.window_config()
        with patch.object(time, "time", return_value=self.now), patch.object(time, "sleep", side_effect=self.fail):
            attempt = window.Start(config, "A", fixture.launch.metadata, fixture.launch.reserve)
            self.assertEqual(attempt.run(self.fail, dry_run=False), 0)
        self.reading(slot(10080, self.now + 500), slot(300, self.now + 10, 90))
        self.assert_plan(A=("blocked", self.now + 515))
        self.reading(slot(10080, self.now + 10, 90), slot(300, self.now + 50, 90))
        self.assert_plan(A=("blocked", self.now + 65))
        named = window.Start(config, "A", fixture.launch.metadata, fixture.launch.reserve).plan(self.now)
        self.assertEqual((named.state, named.next_at), ("blocked", self.now + 65))
        self.assertIn("reserve", named.note)
        self.reading(weekly, slot(300, None, 90))
        self.assert_plan(A=("blocked", None))
        self.kit.configure("[usage_reserve]\nweekly = 100\n" + WEEKLY)
        self.assert_plan(A=("blocked", None))
        self.reading(slot(10080, self.now - 604800), seen_at=self.now - 604801)
        self.assert_plan(A=("idle", None))
        self.kit.configure(RESERVES + "[window_start.A]\nfive_hour = true\n")
        self.reading(slot(300, self.now - 60), slot(10080, self.now + 17925, 90))
        self.assert_plan(A=("blocked", None))
        self.kit.configure(RESERVES + WEEKLY + "five_hour = true\n")
        self.assert_plan(A=("blocked", self.now + 17940))

    def test_only_an_explicit_account_and_window_can_send(self):
        self.reading(slot(300, self.now - 60), slot(10080, self.now + 86400))
        self.kit.trusted()
        for config in ("", RESERVES, RESERVES + "[window_start.B]\nfive_hour = true\n",
                       RESERVES + "[window_start.A]\n", RESERVES + "[window_start.A]\nfive_hour = false\n",
                       RESERVES + "[window_start.A]\nfive_hours = true\n", RESERVES + WEEKLY):
            with self.subTest(config=config):
                self.kit.configure(config)
                self.check(env={"OPENAI_API_KEY": "conflict"})
        self.assertFalse((self.kit.root / "accounts").exists())
        self.assertEqual(set(self.kit.guard_dir.iterdir()), {self.kit.marker, self.path})

    def test_preview_and_unseeded_check_do_not_open_a_login_or_create_state(self):
        (self.kit.home / ".secrets/codex-A.json").write_text("not a login")
        self.assertIn("guarded", self.check(preview=True).stdout)
        self.check()
        self.assertFalse(self.kit.state.exists())
        # A display-only snapshot may come from an unguarded session. It cannot authorize a request.
        self.kit.seed(self.kit.state / "accounts/codex-A.json", {
            "usage": {"seen_at": self.now - 100, "primary": slot(10080, self.now - 60), "secondary": None}})
        self.assertIn("guarded", self.check(preview=True).stdout)
        self.check()
        self.assertFalse(self.kit.guard_dir.exists())
        self.reading(slot(10080, self.now - 60))
        before = self.path.read_bytes()
        preview = self.check(preview=True, env={"OPENAI_API_KEY": "conflict"})
        self.assertIn("weekly", preview.stdout)
        self.assertIn("due", preview.stdout)
        self.assertEqual(list(self.kit.guard_dir.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.kit.root / "accounts").exists())

    def test_batch_reads_the_configured_names_and_only_starts_the_due_account(self):
        self.kit.configure(RESERVES + WEEKLY + "[window_start.other]\nweekly = true\n"
                           "[window_start.disabled]\nweekly = false\n")
        self.kit.credential("other", "other-user", fixture.WORKSPACE)
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60))
        self.reading(slot(10080, self.now + 600), slot(300, self.now - 60), account="other", owner=fixture.TAG_B)
        before = snapshot(self.kit.home)

        def run(*args):
            result = self.kit.run_codex("--windows", *args, env=self.reply(slot(10080, self.now + 603000)))
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        preview = run()
        self.assertIn("weekly due", run("A"))
        self.assertIn("Next target", run("other"))
        self.assertEqual(len(preview.splitlines()), 2)
        self.assertIn("A: due", preview)
        self.assertIn("other: waiting", preview)
        self.assertIn(fixture.launch.reserve.timestamp(self.now - 45), run("--plan"))
        self.assertEqual(snapshot(self.kit.home), before)
        self.assertFalse(self.kit.record.exists())
        self.assertIn("A: confirmed", run("--now"))
        self.assertEqual(len(self.kit.recorded()["hooks"]), 1)
        self.assertIn(fixture.launch.reserve.timestamp(self.now + 615), run("--plan"))
        self.assertEqual(run("--now"), "")
        self.assertFalse(self.kit.record.exists())
        self.assertFalse((self.kit.home / ".config/systemd").exists())

    def test_batch_and_private_flags_fail_closed(self):
        self.reading(slot(10080, self.now - 60))
        self.kit.trusted()
        for args in (["--windows", "--signal"], ["--windows", "--event"], ["--windows", "--Now"],
                     ["--window-event"], ["--window-signal"], ["--windows", "--now", "A", "private"],
                     ["--windows", "--dry-run"], ["--start-window", "A"], ["--window-plan"]):
            result = self.kit.run_codex(*args, env={"INVOCATION_ID": "test", "SYSTEMD_EXEC_PID": "0"})
            self.assertEqual(result.returncode, 2, args)
            self.assertNotIn("private", result.stderr)
            self.assertFalse(self.kit.record.exists())
        (self.kit.kit / "lib/codex-as/batch.py").unlink()
        result = self.kit.run_codex("--windows", "--now")
        self.assertEqual(result.returncode, 1)
        self.assertIn("incomplete install", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.kit.record.exists())
        self.assertIn("weekly", self.check(preview=True).stdout)

    def test_reserve_flags_cannot_disable_protection_and_a_different_login_does_not_send(self):
        self.reading(slot(10080, self.now - 60), owner=fixture.TAG_B)
        self.kit.trusted()
        bad = self.kit.run_codex("--reserve-5h", "off", "--reserve-weekly", "off", "--windows", "--now", "A")
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(self.kit.record.exists())
        self.assertIn("login", self.check(code=1).stderr)
        self.assertFalse(list(self.kit.guard_dir.glob("codex-window-*.json")))

    def test_a_current_reserve_defers_without_spending_the_attempt(self):
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60), slot(300, self.now + 600, 90))
        self.assertIn("reserve", self.check(preview=True).stdout)
        self.check()
        self.assertEqual(set(self.kit.guard_dir.iterdir()), {self.kit.marker, self.path})
        self.reading(slot(10080, self.now - 60), slot(300, self.now - 10, 90))
        new = self.now + 604800
        done = self.check(env=self.reply(slot(10080, new)), ran=True)
        self.assertIn("weekly", done.stdout)
        self.assertEqual(self.kit.attested()["usage"]["primary"]["resets_at"], new)
        self.assertIn("weekly", self.check(preview=True).stdout)
        self.check()

    def test_reserving_the_entire_new_allowance_forbids_an_unattended_start(self):
        self.kit.configure("[usage_reserve]\nweekly = 100\n" + WEEKLY)
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60))
        self.assertIn("reserve", self.check(preview=True).stdout)
        self.check()
        self.assertEqual(set(self.kit.guard_dir.iterdir()), {self.kit.marker, self.path})

    def test_a_window_without_a_reset_still_protects_its_reserve_but_never_triggers(self):
        self.kit.trusted()
        weekly = slot(10080, self.now - 60)
        for reserve, used, note in ((100, 0, "100% reserve"), (10, 91, "reserve to clear")):
            with self.subTest(reserve=reserve):
                self.kit.configure(f"[usage_reserve]\nfive_hour = {reserve}\n" + WEEKLY)
                self.reading(slot(300, None, used), weekly)
                self.assertIn(note, self.check(preview=True).stdout)
                self.check()
                self.assertEqual(set(self.kit.guard_dir.iterdir()), {self.kit.marker, self.path})
        self.kit.configure(RESERVES + WEEKLY)
        self.reading(slot(300, self.now - 60), slot(10080, None))
        self.assertIn("no guarded reset", self.check(preview=True).stdout)
        self.check()
        self.reading(weekly, {"window_minutes": 300, "used_percent": 89})
        self.assertIn("weekly due", self.check(preview=True).stdout)

    def test_lost_window_module_stops_only_the_new_command(self):
        (self.kit.kit / "lib/codex-as/window.py").unlink()
        self.assertIn("incomplete install", self.check(preview=True, code=1).stderr)
        self.assertEqual(self.kit.run_codex("--list").stdout, "A\n")

    def test_both_lengths_start_together_and_a_replayed_snapshot_cannot_send_again(self):
        self.kit.configure(RESERVES + WEEKLY + "five_hour = true\n")
        self.kit.trusted()
        self.reading(slot(300, self.now - 60), slot(10080, self.now - 60))
        old = self.path.read_bytes()
        future = self.reply(slot(10080, self.now + 604800), slot(300, self.now + 18000))
        confirmed = self.check(env=future, ran=True)
        self.assertIn("weekly", confirmed.stdout)
        self.assertIn("five-hour", confirmed.stdout)
        self.assertEqual(len(self.kit.recorded()["hooks"]), 1)
        self.path.write_bytes(old)
        self.check(env=future)

    def test_a_codex_that_cannot_run_is_refused_before_an_attempt(self):
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60))
        (self.kit.base / "fake bin/codex").write_text("#!/bin/sh\nexit 127\n")  # as env without node
        result = self.check(code=1)
        self.assertEqual(result.stderr, "codex-as: codex --version failed with status 127; no launch performed.\n")
        self.assertEqual(list(self.kit.guard_dir.glob("codex-window-*.json")), [])

    def test_zero_exit_without_the_requested_window_is_an_unconfirmed_attempt(self):
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60))
        old = self.path.read_bytes()
        self.check(env=self.reply(slot(300, self.now + 18000)), ran=True, code=1)
        self.path.write_bytes(old)
        self.check(env=self.reply(slot(10080, self.now + 604800)))

    def test_confirmation_matches_each_due_reset_against_the_stored_reading(self):
        self.kit.configure(RESERVES + WEEKLY + "five_hour = true\n")
        window, config = self.window_config()
        attempt = window.Start(config, "A", fixture.launch.metadata, fixture.launch.reserve)
        self.reading(slot(300, self.now - 60), slot(10080, self.now - 60))
        self.assertTrue(attempt.plan(self.now).due)
        self.assertTrue(attempt.claim(fixture.TAG))
        five, weekly = self.now + 7200, self.now + 86400
        witnessed = {"seen_at": self.now, "primary": slot(300, five), "secondary": slot(10080, weekly)}
        for stored_five, stored_weekly, matches in (
                (five + 120, weekly - 120, True), (five + 121, weekly, False),
                (five, weekly - 121, False), (five, None, False), (None, weekly, False)):
            with self.subTest(five=stored_five, weekly=stored_weekly), redirect_stdout(io.StringIO()) as output:
                self.reading(slot(10080, stored_weekly), slot(300, stored_five), seen_at=self.now)
                self.assertEqual(attempt.confirm(fixture.TAG, witnessed), matches)
                self.assertEqual("confirmed" in output.getvalue(), matches)

    def test_unverified_state_and_missing_protection_stop_the_request(self):
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60))
        self.path.chmod(0o644)
        self.check(code=1)
        self.path.chmod(0o600)
        self.kit.guard_dir.chmod(0o755)
        self.check(preview=True, code=1)
        self.kit.guard_dir.chmod(0o700)
        self.kit.configure(WEEKLY)
        self.assertIn("reserve", self.check(code=1).stderr)
        self.assertFalse(list(self.kit.guard_dir.glob("codex-window-*.json")))

    def test_five_hour_only_and_a_weekly_only_plan(self):
        self.kit.configure(RESERVES + "[window_start.A]\nfive_hour = true\n")
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60))
        self.check()
        self.reading(None, slot(300, self.now - 60))
        result = self.check(env=self.reply(slot(300, self.now + 18000)), ran=True)
        self.assertIn("five-hour", result.stdout)
        self.assertNotIn("weekly", result.stdout)

    def test_named_checks_never_sleep_for_nearby_targets(self):
        window, config = self.window_config()
        with patch.object(time, "time", return_value=self.now), patch.object(time, "sleep", side_effect=self.fail):
            for ahead in (1, 60, 61):
                self.reading(slot(10080, self.now + ahead - 15))
                attempt = window.Start(config, "A", fixture.launch.metadata, fixture.launch.reserve)
                with self.subTest(ahead=ahead), redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(attempt.run(self.fail, dry_run=True), 0)
                    self.assertIn(fixture.launch.reserve.timestamp(self.now + ahead), output.getvalue())
                    self.assertEqual(attempt.run(self.fail, dry_run=False), 0)
            self.assertEqual(list(self.kit.guard_dir.iterdir()), [self.path])

    def test_another_client_can_move_the_reset_before_claim(self):
        window, config = self.window_config()
        self.reading(slot(10080, self.now - 15))

        def preflight(config, account, attempt):
            self.reading(slot(10080, self.now + 300))
            self.assertFalse(attempt.claim(fixture.TAG))
            return 0

        with patch.object(time, "time", return_value=self.now):
            attempt = window.Start(config, "A", fixture.launch.metadata, fixture.launch.reserve)
            self.assertTrue(attempt.plan(self.now).due)
            self.assertEqual(attempt.run(preflight, dry_run=False), 0)
        self.assertEqual(list(self.kit.guard_dir.iterdir()), [self.path])
