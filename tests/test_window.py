"""Codex window starts from synthetic usage and a private temporary state directory."""

from concurrent.futures import ProcessPoolExecutor
import fcntl
import importlib.util
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


launcher = load("kit_window_launcher", "lib/codex-as/launch.py")
window = launcher.window_module("window")
accounts = launcher.metadata
NOW = 1_800_000_000
BOTH = {"weekly", "five_hour"}
TAG, OTHER = "0123456789abcdef", "1234567890abcdef"


def slot(minutes, reset):
    return {"used_percent": 25, "window_minutes": minutes, "resets_at": reset}


class Readings(unittest.TestCase):
    def test_window_shares_the_launchers_usage_reader(self):
        self.assertIs(window.usage, launcher.usage)

    def test_lengths_in_either_slot_including_a_weekly_only_plan(self):
        weekly, five = slot(10080, NOW + 604800), slot(300, NOW + 18000)
        for first, second in ((weekly, five), (five, weekly)):
            self.assertEqual(window.read_resets({"seen_at": NOW, "primary": first, "secondary": second}, NOW),
                             {"weekly": NOW + 604800, "five_hour": NOW + 18000})
        for second in (None, slot(60, NOW + 60), slot(None, NOW + 60), slot(300, None)):
            self.assertEqual(window.read_resets({"seen_at": NOW, "primary": weekly, "secondary": second}, NOW),
                             {"weekly": NOW + 604800})

    def test_no_guess_without_a_reset(self):
        for data in (None, {}, {"seen_at": NOW}, {"seen_at": NOW, "primary": slot(10080, None)}):
            self.assertEqual(window.read_resets(data, NOW), {})

    def test_bad_timestamp_or_slot_invalidates_the_reading_without_echoing_it(self):
        good = {"seen_at": NOW, "primary": slot(300, NOW + 100)}
        cases = [[], {"primary": good["primary"]}]
        cases.extend({**good, "seen_at": t} for t in (None, 0, True, 1.5, NOW + 6))
        for second in ("private", slot(300, NOW + 100), slot(300, None), slot(10080, NOW + 604806),
                       slot(10080, False), slot(10080, "private"),
                       {**slot(10080, NOW + 10), "used_percent": -1}):
            cases.append({**good, "secondary": second})
        for bad in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as error:
                    window.read_resets(bad, NOW)
                self.assertNotIn("private", str(error.exception))

    def test_a_reset_during_the_reply_keeps_both_windows(self):
        """A reading is stamped with the end of the reply whose start its limits came with."""
        resets = {"five_hour": NOW - 40, "weekly": NOW + 86400}
        snapshot = {"seen_at": NOW, "primary": slot(300, NOW - 40), "secondary": slot(10080, NOW + 86400)}
        self.assertEqual(window.read_resets(snapshot, NOW), resets)
        self.assertEqual(window.next_start({"weekly"}, resets, {}, NOW), (NOW + 86415, {}))

    def test_clock_slack_at_observation_and_reset(self):
        snapshot = {"seen_at": NOW + 5, "primary": slot(300, NOW + 18010), "secondary": slot(10080, NOW + 5)}
        self.assertEqual(window.read_resets(snapshot, NOW), {"five_hour": NOW + 18010, "weekly": NOW + 5})
        with self.assertRaises(ValueError):
            window.read_resets({**snapshot, "primary": slot(300, NOW + 18011)}, NOW)


class Timing(unittest.TestCase):
    def test_due_at_fifteen_seconds_after_the_first_enabled_reset(self):
        resets = {"five_hour": NOW, "weekly": NOW + 60}
        self.assertEqual(window.next_start(BOTH, resets, {}, NOW + 14), (NOW + 15, {}))
        self.assertEqual(window.next_start(BOTH, resets, {}, NOW + 15), (NOW + 15, {"five_hour": NOW}))
        self.assertEqual(window.next_start({"weekly"}, resets, {}, NOW + 15), (NOW + 75, {}))
        self.assertEqual(window.next_start(set(), resets, {}, NOW + 90), (None, {}))
        self.assertEqual(window.next_start(BOTH, {}, {}, NOW), (None, {}))

    def test_one_start_covers_all_expired_windows_including_one_just_reset(self):
        for when in (NOW, NOW + 1, NOW + 15):
            resets = {"weekly": NOW, "five_hour": when}
            self.assertEqual(window.next_start(BOTH, resets, {}, NOW + 15), (NOW + 15, resets))
        resets = {"weekly": NOW, "five_hour": NOW + 16}
        self.assertEqual(window.next_start(BOTH, resets, {}, NOW + 15), (NOW + 15, {"weekly": NOW}))

    def test_ignore_an_expired_reading_after_a_full_additional_window(self):
        for name, seconds in (("weekly", 604800), ("five_hour", 18000)):
            resets = {name: NOW}
            self.assertEqual(window.next_start(BOTH, resets, {}, NOW + seconds - 1), (NOW + 15, resets))
            self.assertEqual(window.next_start(BOTH, resets, {}, NOW + seconds), (None, {}))

    def test_old_and_jittered_resets_do_not_hide_a_new_cycle(self):
        attempted = {"weekly": NOW, "five_hour": NOW}
        for reset in (NOW - 300, NOW, NOW + 120):
            resets = {"weekly": reset, "five_hour": NOW + 18000}
            self.assertEqual(window.next_start(BOTH, resets, attempted, NOW + 200), (NOW + 18015, {}))
        new = {"weekly": NOW + 604800}
        self.assertEqual(window.next_start(BOTH, new, attempted, NOW + 604815), (NOW + 604815, new))

    def test_confirmation_needs_a_new_future_reset_for_each_due_window(self):
        due = {"weekly": NOW, "five_hour": NOW}
        fresh = {"weekly": NOW + 604800, "five_hour": NOW + 18000}
        self.assertTrue(window.confirmed(due, fresh, NOW + 15))
        self.assertFalse(window.confirmed({}, fresh, NOW + 15))
        for readings in ({}, {"weekly": fresh["weekly"]}, {"five_hour": fresh["five_hour"]}, due,
                         {**fresh, "weekly": NOW + 120}):
            self.assertFalse(window.confirmed(due, readings, NOW + 15))
        self.assertFalse(window.confirmed(due, fresh, NOW + 18000))


def race(directory):
    return window.claim(accounts, directory, TAG, {"weekly": NOW, "five_hour": NOW})


class Claims(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.directory = self.home / "guard"
        self.directory.mkdir(mode=0o700)
        self.path = self.directory / f"codex-window-{TAG}.json"
        self.due = {"weekly": NOW}

    def test_lookup_and_empty_claim_write_nothing(self):
        self.assertEqual(window.attempts(accounts, self.directory, TAG), {})
        self.assertFalse(window.claim(accounts, self.directory, TAG, {}))
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_failed_replacement_preserves_the_previous_attempt_and_releases_the_lock(self):
        self.assertTrue(window.claim(accounts, self.directory, TAG, self.due))
        later = {"weekly": NOW + 604800}
        files = set(self.directory.iterdir())
        with patch.object(os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                window.claim(accounts, self.directory, TAG, later)
        self.assertEqual(set(self.directory.iterdir()), files)
        self.assertEqual(window.attempts(accounts, self.directory, TAG), self.due)
        self.assertTrue(window.claim(accounts, self.directory, TAG, later))

    def test_owner_scope_replay_jitter_and_later_cycles(self):
        self.assertTrue(window.claim(accounts, self.directory, TAG, self.due))
        for reset in (NOW - 604800, NOW, NOW + 120):
            self.assertFalse(window.claim(accounts, self.directory, TAG, {"weekly": reset}))
        self.assertFalse(window.claim(accounts, self.directory, TAG, {"weekly": NOW, "five_hour": NOW}))
        self.assertEqual(window.attempts(accounts, self.directory, TAG), self.due)
        self.assertTrue(window.claim(accounts, self.directory, OTHER, self.due))
        self.assertTrue(window.claim(accounts, self.directory, TAG, {"five_hour": NOW}))
        self.assertTrue(window.claim(accounts, self.directory, TAG, {"weekly": NOW + 604800}))
        self.assertEqual(window.attempts(accounts, self.directory, TAG), {"weekly": NOW + 604800, "five_hour": NOW})
        self.assertEqual(window.attempts(accounts, self.directory, OTHER), self.due)

    def test_concurrent_processes_get_one_permit_for_both_windows(self):
        context = multiprocessing.get_context("spawn")
        start = context.Barrier(3, timeout=15)
        with patch.dict(os.environ, {"HOME": str(self.home)}, clear=True):
            with ProcessPoolExecutor(3, mp_context=context, initializer=start.wait) as pool:
                self.assertEqual(sum(pool.map(race, [self.directory] * 3)), 1)
        self.assertEqual(window.attempts(accounts, self.directory, TAG), {"weekly": NOW, "five_hour": NOW})

    def test_reject_unsafe_directories_and_tags_before_writing(self):
        link = self.home / "link"
        link.symlink_to(self.directory)
        for directory, tag in ((link, TAG), (self.directory, TAG.upper()), (self.directory, "../" + TAG),
                               (self.directory, None), (self.directory, TAG[:-1])):
            with self.subTest(directory=directory, tag=tag):
                with self.assertRaises(ValueError):
                    window.attempts(accounts, directory, tag)
                with self.assertRaises(ValueError):
                    window.claim(accounts, directory, tag, self.due)
        self.directory.chmod(0o755)
        with self.assertRaises(ValueError):
            window.claim(accounts, self.directory, TAG, self.due)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_invalid_attempts_cannot_be_written_or_treated_as_absent(self):
        for invalid in ({"unknown": NOW}, {"weekly": True}, {"five_hour": 0}, {"weekly": "private"},
                        {"weekly": 253402300800}, {"weekly": NOW, "five_hour": None}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                window.claim(accounts, self.directory, TAG, invalid)
        self.assertFalse(self.path.exists())
        for invalid in ({}, {"owner": OTHER, "attempted": self.due}, {"owner": TAG, "attempted": {}},
                        {"owner": TAG, "attempted": {"weekly": False}}, {"owner": TAG, "attempted": {"bad": NOW}}):
            accounts.write(self.path, invalid)
            with self.subTest(invalid=invalid):
                self.assert_refused()
                self.assertEqual(accounts.read(self.path), invalid)

    def assert_refused(self):
        with self.assertRaises(ValueError) as read_error:
            window.attempts(accounts, self.directory, TAG)
        self.assertNotIn(TAG, str(read_error.exception))
        with self.assertRaises(ValueError) as claim_error:
            window.claim(accounts, self.directory, TAG, self.due)
        self.assertNotIn(TAG, str(claim_error.exception))

    def test_malformed_or_unsafe_state_is_preserved(self):
        self.path.write_text("{")
        self.path.chmod(0o600)
        self.assert_refused()
        self.assertEqual(self.path.read_text(), "{")
        accounts.write(self.path, {"owner": TAG, "attempted": {"weekly": NOW - 604800}})
        self.path.chmod(0o644)
        self.assert_refused()
        target = self.path.rename(self.home / "target")
        target.chmod(0o600)
        self.path.symlink_to(target)
        self.assert_refused()
        self.assertTrue(self.path.is_symlink())

    def test_busy_lock_cannot_grant_or_consume_a_permit(self):
        lock = self.path.with_suffix(".lock")
        lock.touch(mode=0o600)
        with lock.open("r+b") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            self.assertFalse(window.claim(accounts, self.directory, TAG, self.due))
        self.assertTrue(window.claim(accounts, self.directory, TAG, self.due))

    def test_unsafe_lock_cannot_grant_a_permit(self):
        lock = self.path.with_suffix(".lock")
        lock.touch(mode=0o600)
        os.link(lock, self.home / "other")
        with self.assertRaises(ValueError):
            window.claim(accounts, self.directory, TAG, self.due)
        self.assertFalse(self.path.exists())
