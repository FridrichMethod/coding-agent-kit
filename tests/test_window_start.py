"""Use the same isolated account and native stand-in as the Codex guard tests."""

from contextlib import redirect_stdout
import io
import json
import os
import time
import unittest
from unittest.mock import patch

import test_codex_guard as fixture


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

    def reading(self, primary, secondary=None, owner=fixture.TAG, *, seen_at=None):
        seen = self.now - 100 if seen_at is None else seen_at
        data = {"owner": owner, "usage": {"seen_at": seen, "primary": primary, "secondary": secondary},
                "launch": "codex-as-A-1-1700000000", "rollout": "2026/10/15/rollout-2026-10-15T03-00-00-"
                + fixture.THREAD + ".jsonl"}
        self.kit.seed(self.path, data)

    def window_config(self):
        window = fixture.load("window_start", self.kit.kit / "lib/codex-as/window.py")
        with patch.dict(os.environ, self.kit.env, clear=True):
            return window, fixture.settings.load()

    def reply(self, primary, secondary=None):
        lines = fixture.literal_turn(fixture.TURN_1, fixture.THREAD, 1.0, calls=0)
        limits = lines[-2]["payload"]["rate_limits"]
        limits.update(primary=primary, secondary=secondary)
        return {"FAKE_ROLLOUTS": json.dumps([{"thread": fixture.THREAD, "creator": [fixture.USER, fixture.WORKSPACE],
                                             "lines": lines}])}

    def check(self, *suffix, env=None, code=0, ran=False):
        result = self.kit.run_codex("--start-window", "A", *suffix, env=env)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(self.kit.record.exists(), ran, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("alice@example.com", result.stdout + result.stderr)
        self.assertNotIn(fixture.TAG, result.stdout + result.stderr)
        return result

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
        self.assertIn("guarded", self.check("--dry-run").stdout)
        self.check()
        self.assertFalse(self.kit.state.exists())
        # A display-only snapshot may come from an unguarded session. It cannot authorize a request.
        self.kit.seed(self.kit.state / "accounts/codex-A.json", {
            "usage": {"seen_at": self.now - 100, "primary": slot(10080, self.now - 60), "secondary": None}})
        self.assertIn("guarded", self.check("--dry-run").stdout)
        self.check()
        self.assertFalse(self.kit.guard_dir.exists())
        self.reading(slot(10080, self.now - 60))
        before = self.path.read_bytes()
        preview = self.check("--dry-run", env={"OPENAI_API_KEY": "conflict"})
        self.assertIn("weekly", preview.stdout)
        self.assertIn("due", preview.stdout)
        self.assertEqual(list(self.kit.guard_dir.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.kit.root / "accounts").exists())

    def test_reserve_flags_cannot_disable_protection_and_a_different_login_does_not_send(self):
        self.reading(slot(10080, self.now - 60), owner=fixture.TAG_B)
        self.kit.trusted()
        bad = self.kit.run_codex("--reserve-5h", "off", "--reserve-weekly", "off", "--start-window", "A")
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(self.kit.record.exists())
        self.assertIn("login", self.check(code=1).stderr)
        self.assertFalse(list(self.kit.guard_dir.glob("codex-window-*.json")))

    def test_a_current_reserve_defers_without_spending_the_attempt(self):
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60), slot(300, self.now + 600, 90))
        self.assertIn("reserve", self.check("--dry-run").stdout)
        self.check()
        self.assertEqual(set(self.kit.guard_dir.iterdir()), {self.kit.marker, self.path})
        self.reading(slot(10080, self.now - 60), slot(300, self.now - 10, 90))
        new = self.now + 604800
        done = self.check(env=self.reply(slot(10080, new)), ran=True)
        self.assertIn("weekly", done.stdout)
        self.assertEqual(self.kit.attested()["usage"]["primary"]["resets_at"], new)
        self.assertIn("weekly", self.check("--dry-run").stdout)
        self.check()

    def test_reserving_the_entire_new_allowance_forbids_an_unattended_start(self):
        self.kit.configure("[usage_reserve]\nweekly = 100\n" + WEEKLY)
        self.kit.trusted()
        self.reading(slot(10080, self.now - 60))
        self.assertIn("reserve", self.check("--dry-run").stdout)
        self.check()
        self.assertEqual(set(self.kit.guard_dir.iterdir()), {self.kit.marker, self.path})

    def test_a_window_without_a_reset_still_protects_its_reserve_but_never_triggers(self):
        self.kit.trusted()
        weekly = slot(10080, self.now - 60)
        for reserve, used, note in ((100, 0, "100% reserve"), (10, 91, "reserve to clear")):
            with self.subTest(reserve=reserve):
                self.kit.configure(f"[usage_reserve]\nfive_hour = {reserve}\n" + WEEKLY)
                self.reading(slot(300, None, used), weekly)
                self.assertIn(note, self.check("--dry-run").stdout)
                self.check()
                self.assertEqual(set(self.kit.guard_dir.iterdir()), {self.kit.marker, self.path})
        self.kit.configure(RESERVES + WEEKLY)
        self.reading(slot(300, self.now - 60), slot(10080, None))
        self.assertIn("no guarded reset", self.check("--dry-run").stdout)
        self.check()
        self.reading(weekly, {"window_minutes": 300, "used_percent": 89})
        self.assertIn("weekly due", self.check("--dry-run").stdout)

    def test_lost_window_module_stops_only_the_new_command(self):
        (self.kit.kit / "lib/codex-as/window.py").unlink()
        self.assertIn("incomplete install", self.check("--dry-run", code=1).stderr)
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
        self.assertTrue(attempt.plan(self.now)[1])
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
        self.check("--dry-run", code=1)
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

    def test_preview_and_distant_targets_never_wait_and_a_second_client_can_move_the_reset(self):
        window, config = self.window_config()
        self.reading(slot(10080, self.now + 46))
        waits = []

        def advance(seconds):
            waits.append(seconds)
            self.now += seconds
            self.reading(slot(10080, self.now + 600))

        def run(dry):
            attempt = window.Start(config, "A", fixture.launch.metadata, fixture.launch.reserve)
            with patch.object(window.time, "time", lambda: self.now), patch.object(window.time, "sleep", advance):
                self.assertEqual(attempt.run(self.fail, dry_run=dry), 0)

        run(False)
        self.reading(slot(10080, self.now + 45))
        with redirect_stdout(io.StringIO()) as output:
            run(True)
        expected = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now + 60))
        self.assertIn(expected, output.getvalue())
        self.assertEqual(waits, [])
        run(False)
        self.assertEqual(waits, [60])
        self.assertEqual(list(self.kit.guard_dir.iterdir()), [self.path])
