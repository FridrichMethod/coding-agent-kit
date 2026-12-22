"""Opt-in systemd delivery with an isolated home, clock and user manager."""

import importlib.util
import io
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "lib/codex-as/schedule.py"
WATCH = "coding-agent-kit-codex-windows.path"
ALARM = "coding-agent-kit-codex-alarm.timer"
NOW = 1_800_000_000
spec = importlib.util.spec_from_file_location("schedule_settings", ROOT / "lib/coding-agent-kit/config.py")
settings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(settings)


@unittest.skipIf(os.name == "nt", "Linux user manager")
class Schedule(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="codex wake ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.runtime = self.home / "run"
        self.guard = self.home / ".local/state/coding-agent-kit/guard"
        self.units = self.home / ".config/systemd/user"
        self.events = self.guard / "window-events"
        self.pending = self.events / "pending"
        self.calendar = self.runtime / "systemd/user" / (ALARM + ".d") / "next.conf"
        for directory in (self.runtime, self.guard, self.home / ".config"):
            directory.mkdir(mode=0o700, parents=True)
        self.assertTrue(SOURCE.is_file(), "missing window scheduler")
        spec = importlib.util.spec_from_file_location("codex_schedule", SOURCE)
        self.module = importlib.util.module_from_spec(spec)
        self.module.settings = settings
        spec.loader.exec_module(self.module)
        self.active = False
        self.calls = []
        self.actions = []
        self.now = NOW
        self.next = NOW + 3600
        self.failed = False

    def control(self, *args):
        self.calls.append(args)
        if args == ("show", "-p", "Version", "--value"):
            return "255.4-1ubuntu8\n"
        if args[0] == "show":
            current = self.calendar.read_text().split("@")[1].strip() if self.calendar.exists() else ""
            return "SubState=waiting\nNeedDaemonReload=no\nNextElapseUSecRealtime=" + (
                time.strftime("%a %Y-%m-%d %H:%M:%S UTC", time.gmtime(int(current))) if current else "")
        if args[0] == "enable":
            self.active = True
        elif args[0] == "disable":
            self.active = False
        elif args[0] == "is-active":
            return self.active
        return True

    def plan(self, mode):
        self.actions.append(mode == "--event")
        return self.next, self.failed

    def invoke(self, mode, plan=None, control=None):
        with patch.dict(os.environ, {"HOME": str(self.home), "XDG_RUNTIME_DIR": str(self.runtime)}, clear=True):
            return self.module.command(self.home, mode, plan or self.plan, control or self.control, lambda: self.now)

    def enable(self):
        self.assertEqual(self.invoke("--enable"), 0)
        self.assertTrue(self.active)
        self.assertIn(("enable", "--now", WATCH), self.calls)
        self.assertNotIn(("daemon-reload",), self.calls)
        self.assertEqual(self.events.stat().st_mode & 0o777, 0o700)
        self.assertNotIn(True, self.actions)
        self.actions.clear()
        self.calls.clear()

    def test_control_asks_the_user_manager_and_reads_its_answers(self):
        seen = []

        def run(command, **options):
            seen.append((command, options["env"]))
            return subprocess.CompletedProcess(command, self.code, "text\n" if options["stdout"] else None)

        with patch.object(self.module.subprocess, "run", run):
            for args, code, answer in ((("is-active", "--quiet", WATCH), 0, True), (("is-active", "--quiet", WATCH), 3, False),
                                       (("is-active", "--quiet", WATCH), 4, False), (("show", ALARM), 0, "text\n"),
                                       (("restart", ALARM), 0, True)):
                self.code = code
                self.assertEqual(self.module.control(self.home, *args), answer, (args, code))
            for args, self.code in ((("is-active", "--quiet", WATCH), 1), (("restart", ALARM), 3)):
                with self.assertRaisesRegex(OSError, f"systemctl --user {args[0]} failed"):
                    self.module.control(self.home, *args)
        for command, env in seen:
            self.assertEqual(command[:2], ["/usr/bin/systemctl", "--user"])
            self.assertEqual((env["XDG_CONFIG_HOME"], env["TZ"], env["LC_ALL"]), (str(self.home / ".config"), "UTC", "C"))

    def test_inactive_events_cannot_schedule_or_spend(self):
        self.assertFalse(self.invoke("--event"))
        self.assertNotIn(True, self.actions)
        self.assertFalse(self.events.exists())

    def test_status_checks_the_loaded_date_without_planning_or_writing(self):
        with patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(self.invoke("--status"), 0)
            self.assertIn("inactive", out.getvalue())
            self.assertFalse(self.units.exists())
            self.assertFalse(self.calendar.parent.exists())
            self.enable()
            self.invoke("--event")
            self.calls.clear()
            self.actions.clear()
            self.assertEqual(self.invoke("--status"), 0)
            self.assertIn("2027-01-15T09:00:00", out.getvalue())
            self.assertEqual([args[0] for args in self.calls], ["is-active", "show"])
            self.now = self.next + 1
            with self.assertRaisesRegex(ValueError, "timer not ready"):
                self.invoke("--status")
            self.assertFalse(self.actions)

    def test_first_login_deadline_change_unchanged_and_idle(self):
        self.enable()
        self.assertEqual(self.invoke("--event"), 0)
        self.assertEqual(self.actions, [True])
        self.assertEqual(self.calendar.read_text(), "[Timer]\nOnCalendar=@1800003600\n")
        self.assertIn(("daemon-reload",), self.calls)
        self.assertIn(("restart", ALARM), self.calls)
        self.calls.clear()
        self.assertEqual(self.invoke("--event"), 0)
        self.assertNotIn(("daemon-reload",), self.calls)
        self.assertNotIn(("restart", ALARM), self.calls)
        self.next = NOW + 20
        self.assertEqual(self.invoke("--event"), 0)
        self.assertEqual(self.calendar.read_text(), "[Timer]\nOnCalendar=@1800000020\n")
        self.next = None
        self.calls.clear()
        self.assertEqual(self.invoke("--event"), 0)
        self.assertFalse(self.calendar.exists())
        self.assertIn(("restart", ALARM), self.calls)

    def test_pending_is_consumed_before_planning_and_a_concurrent_change_survives(self):
        self.enable()
        self.module.signal_event(self.events)
        self.module.signal_event(self.events)
        self.assertEqual(self.pending.stat().st_mode & 0o777, 0o600)

        def during(*args, **kwargs):
            self.assertFalse(self.pending.exists())
            self.module.signal_event(self.events)
            return self.plan(*args, **kwargs)

        self.assertEqual(self.invoke("--event", during), 0)
        self.assertTrue(self.pending.exists())
        self.invoke("--event")
        self.assertFalse(self.pending.exists())

    def test_a_deadline_crossed_during_arming_requests_another_decision(self):
        self.enable()

        def move_clock(*args):
            if args[0] == "restart":
                self.now = self.next + 60
            return self.control(*args)

        self.assertEqual(self.invoke("--event", control=move_clock), 0)
        self.assertTrue(self.pending.exists())
        self.assertEqual(self.actions, [True])
        self.next = self.now + 604800
        self.invoke("--event")
        self.assertFalse(self.pending.exists())
        self.assertIn("OnCalendar=@" + str(self.next), self.calendar.read_text())

    def test_partial_error_preserves_good_deadlines_and_global_failure_does_not_disarm(self):
        self.enable()
        self.failed = True
        self.assertEqual(self.invoke("--event"), 1)
        installed = self.calendar.read_text()
        self.next = None
        self.assertEqual(self.invoke("--event"), 1)
        self.assertEqual(self.calendar.read_text(), installed)
        self.assertFalse(self.pending.exists())

    def test_disable_stops_delivery_and_leaves_other_units_alone(self):
        self.enable()
        self.invoke("--event")
        unrelated = self.units / "other.timer"
        unrelated.write_text("untouched")
        self.module.signal_event(self.events)
        self.assertEqual(self.invoke("--disable"), 0)
        self.assertIn(("disable", "--now", WATCH), self.calls)
        self.assertNotIn(("restart", ALARM), self.calls[self.calls.index(("disable", "--now", WATCH)):])
        self.assertFalse(self.events.exists())
        self.assertFalse(self.calendar.exists())
        self.assertEqual(unrelated.read_text(), "untouched")
        self.actions.clear()
        self.invoke("--event")
        self.assertFalse(self.actions)

    def test_old_manager_fails_before_installing_anything(self):
        with self.assertRaisesRegex(ValueError, "systemd 248"):
            self.invoke("--enable", control=lambda *args: "247")
        self.assertFalse(self.units.exists())
        self.assertFalse(self.events.exists())

    @unittest.skipUnless(sys.platform == "linux" and os.access("/usr/bin/systemctl", os.X_OK), "Linux systemctl")
    def test_enable_needs_opt_in_and_guard_state_before_contacting_systemd(self):
        import test_codex_guard as fixture

        kit = fixture.GuardedLaunch()
        kit.setUp()
        self.addCleanup(kit.doCleanups)
        link = kit.home / ".local/bin/codex-as"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(kit.kit / "bin/codex-as")
        app = fixture.load("enable_check_app", kit.kit / "lib/codex-as/launch.py")
        with patch.dict(os.environ, kit.env, clear=True), patch.object(subprocess, "run", side_effect=self.fail):
            for config, message in (("", "window_start"), ("[window_start.A]\nweekly = true\n", "guarded")):
                kit.configure(config)
                with self.assertRaisesRegex(ValueError, message):
                    app.main(["--windows", "--enable"])
        self.assertFalse((kit.home / ".config/systemd").exists())

    @unittest.skipUnless(sys.platform == "linux" and os.access("/usr/bin/systemctl", os.X_OK), "Linux systemctl")
    def test_from_installed_link_to_one_guarded_start_and_verified_next_alarm(self):
        import test_codex_guard as fixture
        import test_window_start as model

        scenario = model.WindowStart()
        self.addCleanup(scenario.doCleanups)
        scenario.setUp()
        kit = scenario.kit
        kit.trusted()
        link = kit.home / ".local/bin/codex-as"
        link.parent.mkdir(exist_ok=True)
        link.symlink_to(kit.kit / "bin/codex-as")
        app = fixture.load("test_schedule_app", kit.kit / "lib/codex-as/launch.py")
        schedule = app.window_module("schedule")
        load = app.window_module
        self.enterContext(patch.object(app, "window_module", lambda name: schedule if name == "schedule" else load(name)))
        self.enterContext(patch.object(schedule, "control", lambda home, *args: self.control(*args)))
        env = dict(kit.env, INVOCATION_ID="test", SYSTEMD_EXEC_PID=str(os.getpid()), XDG_RUNTIME_DIR=str(self.runtime))
        env.update(scenario.reply(model.slot(10080, scenario.now + 601000)))
        self.enterContext(patch.dict(os.environ, env, clear=True))
        out = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        scenario.reading(model.slot(10080, scenario.now + 300))
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(self.runtime)}):
            with self.assertRaisesRegex(ValueError, "default config and state"):
                app.main(["--windows", "--enable"])
            self.assertFalse(self.calls)
        # Codex works with the caller's PATH but not with the units' own, as with an interpreter only nvm has.
        (link.parent / "python3").symlink_to(sys.executable)
        codex = link.parent / "codex"
        codex.write_text("#!/bin/sh\nexit 127\n")
        codex.chmod(0o700)
        with self.assertRaisesRegex(ValueError, "cannot start Codex with their PATH"):
            app.main(["--windows", "--enable"])
        self.assertFalse(self.calls)
        self.assertFalse(self.units.exists() or (kit.home / ".config/systemd").exists())
        codex.unlink()
        codex.symlink_to(kit.base / "fake bin/codex")
        self.assertEqual(app.main(["--windows", "--enable"]), 0)
        self.assertEqual(app.main(["--window-event"]), 0)
        self.assertIn(f"OnCalendar=@{scenario.now + 315}", self.calendar.read_text())
        self.assertFalse(kit.record.exists())
        scenario.reading(model.slot(10080, scenario.now - 40))
        self.assertEqual(app.main(["--window-signal"]), 0)
        self.assertEqual(app.main(["--window-event"]), 0)
        self.assertEqual(len(kit.recorded()["hooks"]), 1)
        self.assertIn(f"OnCalendar=@{scenario.now + 601015}", self.calendar.read_text())
        kit.record.unlink()
        self.assertEqual(app.main(["--window-event"]), 0)
        self.assertFalse(kit.record.exists())
        kit.configure("invalid toml")
        self.assertEqual(app.main(["--windows", "--status"]), 0)
        self.assertIn("active, next check", out.getvalue())
        self.assertEqual(app.main(["--windows", "--disable"]), 0)
        self.assertFalse(self.calendar.exists())
        self.assertFalse(self.active)

    def test_bad_plan_and_foreign_units_never_enable(self):
        self.assertEqual(self.invoke("--enable", lambda *args: None), 1)
        self.assertFalse(self.active)
        self.units.mkdir(parents=True, exist_ok=True)
        foreign = self.units / WATCH
        foreign.symlink_to(self.home / "external")
        with self.assertRaises((ValueError, OSError)):
            self.invoke("--enable")
        self.assertFalse(self.active)
        self.assertTrue(foreign.is_symlink())
        self.assertFalse((self.home / "external").exists())

    def test_partial_plan_can_enable_delivery_for_the_remaining_names(self):
        self.failed = True
        self.enable()
        self.assertEqual(self.invoke("--event"), 1)
        self.assertIn(f"OnCalendar=@{self.next}", self.calendar.read_text())

    def test_spent_alarm_allows_one_recovery_for_a_global_query_failure_only(self):
        self.enable()
        self.invoke("--event")
        self.now = self.next + 1
        self.next = None
        self.failed = True
        # An account error with a valid response may already have spent quota.
        before = self.calendar.read_text()
        self.assertEqual(self.invoke("--event"), 1)
        self.assertEqual(self.calendar.read_text(), before)
        no_plan = lambda *args, **kwargs: None
        self.assertEqual(self.invoke("--event", plan=no_plan), 1)
        retry = self.calendar.read_text()
        self.assertIn(f"OnCalendar=@{self.now + 90}", retry)
        self.now += 95
        self.calls.clear()
        self.assertEqual(self.invoke("--event", plan=no_plan), 1)
        self.assertEqual(self.calendar.read_text(), retry)
        self.assertNotIn(("restart", ALARM), self.calls)
        self.assertFalse(self.pending.exists())
        self.next = self.now + 500
        self.failed = False
        self.assertEqual(self.invoke("--event"), 0)
        self.assertEqual(self.calendar.read_text(), f"[Timer]\nOnCalendar=@{self.next}\n")

    def test_a_failed_query_preserves_a_future_date(self):
        self.enable()
        self.invoke("--event")
        before = self.calendar.read_text()
        self.assertEqual(self.invoke("--event", plan=lambda *args, **kwargs: None), 1)
        self.assertEqual(self.calendar.read_text(), before)

    def test_an_intervening_valid_plan_cancels_recovery_even_after_a_failed_start(self):
        self.enable()
        self.assertEqual(self.invoke("--event", plan=lambda *args, **kwargs: None), 1)
        self.assertIn(f"OnCalendar=@{NOW + 90}", self.calendar.read_text())
        self.now += 10
        self.next = None
        self.failed = True
        self.module.signal_event(self.events)
        self.assertEqual(self.invoke("--event"), 1)
        self.assertFalse(self.pending.exists())
        self.assertFalse(self.calendar.exists())
        self.assertEqual(self.actions, [True])

    def test_user_overrides_cannot_shadow_the_runtime_calendar(self):
        dropin = self.units / (ALARM + ".d") / "next.conf"
        dropin.parent.mkdir(parents=True)
        dropin.write_text("[Timer]\nOnCalendar=daily\n")
        with self.assertRaises(ValueError):
            self.invoke("--enable")
        self.assertFalse(self.active)
        self.assertEqual(dropin.read_text(), "[Timer]\nOnCalendar=daily\n")

    def test_repair_spent_alarm_in_place_without_resubmitting_the_request(self):
        self.enable()
        self.invoke("--event")
        for fault in ("daemon-reload", "restart", "show", "wrong time"):
            with self.subTest(fault=fault):
                self.now = self.next + 1
                self.next = self.now + 8000
                self.module.signal_event(self.events)
                self.calls.clear()
                self.actions.clear()
                faults = []

                def interrupted(*args):
                    if not faults and args[0] == ("show" if fault == "wrong time" else fault):
                        faults.append(args)
                        if fault == "wrong time":
                            return "SubState=waiting\nNeedDaemonReload=no\nNextElapseUSecRealtime="
                        raise OSError("manager interrupted")
                    return self.control(*args)

                with patch.object(time, "sleep") as pause:
                    self.assertEqual(self.invoke("--event", control=interrupted), 0)
                self.assertEqual(len(faults), 1)
                self.assertEqual(self.actions, [True])
                self.assertEqual(pause.call_count, 1)
                self.assertFalse(self.pending.exists())
                self.assertEqual(self.calendar.read_text(), f"[Timer]\nOnCalendar=@{self.next}\n")
                self.assertEqual(self.calls[-1][0], "show")

    def test_permanent_fault_is_bounded_and_keeps_the_desired_time_for_diagnosis(self):
        self.enable()
        calls = []

        def broken(*args):
            if args[0] == "restart":
                calls.append(args)
                raise OSError("manager disappeared")
            return self.control(*args)

        with patch.object(time, "sleep"), self.assertRaisesRegex(ValueError, "--status"):
            self.invoke("--event", control=broken)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.actions, [True])
        self.assertIn(f"OnCalendar=@{self.next}", self.calendar.read_text())
        self.assertFalse(self.pending.exists())

    def test_generated_units_pass_offline_systemd_checks(self):
        tool = shutil.which("systemd-analyze")
        if not tool:
            self.skipTest("systemd-analyze unavailable")
        self.enable()
        self.invoke("--event")
        env = {"HOME": str(self.home), "XDG_RUNTIME_DIR": str(self.runtime), "PATH": "/usr/bin:/bin",
               "XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_DATA_HOME": str(self.home / ".local/share"),
               "SYSTEMD_UNIT_PATH": f"{self.units}:{self.runtime}/systemd/user:/usr/lib/systemd/user"}
        result = subprocess.run([tool, "--user", "--man=no", "--generators=no", "verify", *self.units.iterdir()],
                                cwd=self.home, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Only the kit's units: this also reports the host's own, whose sockets fail to parse under a long TMPDIR.
        self.assertEqual([line for line in result.stderr.splitlines() if line.startswith(f"{self.units}/")], [])

    @unittest.skipUnless(sys.platform == "linux", "Linux systemd unit files")
    def test_real_offline_unit_lifecycle_and_start_transaction(self):
        """Use the real symlink installer and manager test mode without connecting to a user bus."""
        tool = shutil.which("systemctl")
        systemd = Path("/usr/lib/systemd/systemd")
        if not tool or not systemd.is_file() or os.geteuid() == 0:
            self.skipTest("systemd user test mode unavailable")
        self.enable()
        self.invoke("--event")
        for target in ("default", "basic", "shutdown", "sockets", "timers", "paths"):
            (self.units / (target + ".target")).write_text("[Unit]\nDescription=Test target\n")
        offline = "unix:path=" + str(self.runtime / "no-bus")
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "TZ": "UTC", "LC_ALL": "C",
               "DBUS_SESSION_BUS_ADDRESS": offline, "DBUS_SYSTEM_BUS_ADDRESS": offline,
               "SYSTEMD_GENERATOR_PATH": "/dev/null", "SYSTEMD_ENVIRONMENT_GENERATOR_PATH": "/dev/null",
               "SYSTEMD_UNIT_PATH": f"{self.units}:{self.runtime}/systemd/user", "SYSTEMD_OFFLINE": "1",
               "XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_RUNTIME_DIR": str(self.runtime)}

        def run(*args):
            result = subprocess.run(args, cwd=self.home, env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        link = self.units / "default.target.wants" / WATCH
        run(tool, "--user", "--no-reload", "enable", WATCH)
        self.assertEqual(link.resolve(strict=True), self.units / WATCH)
        for delta in (0, 1800):
            self.next += delta
            self.invoke("--event")
            units = run(systemd, "--user", "--test", "--unit=default.target")
            for name in (WATCH, ALARM, "coding-agent-kit-codex-windows.service", "coding-agent-kit-codex-alarm.path"):
                self.assertIn(name + " -> start", units)
            self.assertIn("OnCalendar: " + time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(self.next)), units)
            self.assertIn("--window-event", units)
        run(tool, "--user", "--no-reload", "disable", WATCH)
        self.assertFalse(link.is_symlink())
        self.assertNotIn(WATCH + " -> start", run(systemd, "--user", "--test", "--unit=default.target"))

    def test_a_marker_with_user_data_is_not_deleted(self):
        self.enable()
        self.pending.write_text("unrelated")
        with self.assertRaises(ValueError):
            self.invoke("--event")
        self.assertEqual(self.pending.read_text(), "unrelated")
        self.assertNotIn(True, self.actions)
        self.assertIn(("--no-block", "stop", WATCH), self.calls)

    def test_bad_marker_or_foreign_calendar_is_refused_before_enabling_or_spending(self):
        self.events.mkdir(mode=0o700)
        self.pending.write_text("private")
        with self.assertRaises(ValueError):
            self.invoke("--enable")
        self.assertFalse(self.active)
        self.pending.unlink()
        self.calendar.parent.mkdir(parents=True, exist_ok=True)
        self.calendar.write_text("unrelated user setting")
        self.calendar.chmod(0o600)
        with self.assertRaises(ValueError):
            self.invoke("--enable")
        self.assertFalse(self.active)
        self.active = True
        with self.assertRaises(ValueError):
            self.invoke("--event")
        self.assertNotIn(True, self.actions)
        self.assertEqual(self.calendar.read_text(), "unrelated user setting")

    def test_a_stale_or_inactive_loaded_timer_is_rearmed_even_when_bytes_match(self):
        self.enable()
        self.invoke("--event")
        due = time.strftime("%a %Y-%m-%d %H:%M:%S UTC", time.gmtime(self.next))
        for status in (f"SubState=dead\nNeedDaemonReload=no\nNextElapseUSecRealtime={due}",
                       f"SubState=waiting\nNeedDaemonReload=yes\nNextElapseUSecRealtime={due}",
                       "SubState=waiting\nNeedDaemonReload=no\nNextElapseUSecRealtime=Fri 2027-01-15 08:00:00 UTC"):
            self.calls.clear()

            def stale(*args):
                if args[0] == "show" and ("restart", ALARM) not in self.calls:
                    return status
                return self.control(*args)

            self.invoke("--event", control=stale)
            self.assertIn(("restart", ALARM), self.calls)

    def test_disable_does_not_depend_on_auxiliary_template_contents(self):
        self.enable()
        alarm = self.units / ALARM
        alarm.write_text("edited")
        self.assertEqual(self.invoke("--disable"), 0)
        self.assertFalse(self.active)
        self.assertEqual(alarm.read_text(), "edited")

    def test_missing_definition_is_not_proof_that_delivery_stopped(self):
        self.enable()
        (self.units / WATCH).unlink()
        with self.assertRaisesRegex(ValueError, "systemctl --user stop"):
            self.invoke("--disable")
        self.module.signal_event(self.events)
        with self.assertRaises(ValueError):
            self.invoke("--event")
        self.assertFalse(self.pending.exists())
        self.assertNotIn(True, self.actions)

    def test_repeated_enable_requests_a_fresh_plan_without_replacing_user_files(self):
        self.enable()
        before = {entry: entry.stat().st_ino for entry in self.units.iterdir()}
        self.assertEqual(self.invoke("--enable"), 0)
        self.assertTrue(self.pending.is_file())
        self.assertEqual({entry: entry.stat().st_ino for entry in self.units.iterdir()}, before)
        self.assertNotIn(True, self.actions)

    def test_a_full_disk_leaves_no_unit_that_a_later_enable_refuses(self):
        limit = resource.getrlimit(resource.RLIMIT_FSIZE)  # Python ignores SIGXFSZ, so a write fails with EFBIG
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, limit[1]))
        try:
            with self.assertRaises(OSError):
                self.invoke("--enable")
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limit)
        self.assertEqual(list(self.units.iterdir()), [])
        self.assertFalse(self.active)
        self.enable()
        self.assertEqual({entry.stat().st_mode & 0o777 for entry in self.units.iterdir()}, {0o600})

    def test_busy_or_unsafe_timer_cannot_authorize_a_request(self):
        self.enable()
        self.calendar.parent.mkdir(parents=True, exist_ok=True)
        self.calendar.symlink_to(self.home / "untouched")
        with self.assertRaises(ValueError):
            self.invoke("--event")
        self.assertNotIn(True, self.actions)
        self.assertFalse((self.home / "untouched").exists())

    def test_no_kit_or_planner_module_cannot_strand_an_event(self):
        self.enable()
        self.module.signal_event(self.events)

        def unavailable(*args, **kwargs):
            raise FileNotFoundError()

        with self.assertRaises(FileNotFoundError):
            self.invoke("--event", plan=unavailable)
        self.assertFalse(self.pending.exists())

    def test_unit_directories_follow_the_group_rule_of_the_configuration_file(self):
        self.units.mkdir(parents=True)
        for path in (self.home / ".config", self.units.parent, self.units):
            path.chmod(0o775)  # what umask 002 makes
        with patch.object(settings, "private_group", return_value=False), \
                self.assertRaisesRegex(ValueError, "not your private group"):
            self.invoke("--enable")
        with patch.object(settings, "private_group", return_value=True):
            self.units.chmod(0o777)
            with self.assertRaisesRegex(ValueError, "writable by other users"):
                self.invoke("--enable")
            self.assertFalse(self.active)
            self.units.chmod(0o775)
            self.enable()
        self.assertTrue((self.units / WATCH).is_file())

    def test_reject_redirected_event_or_timer_state(self):
        self.events.symlink_to(self.runtime)
        with self.assertRaises((ValueError, OSError)):
            self.invoke("--enable")
        self.events.unlink()
        self.enable()
        self.calendar.parent.mkdir(parents=True, exist_ok=True)
        self.calendar.symlink_to(self.home / "external")
        with self.assertRaises((ValueError, OSError)):
            self.invoke("--event")
        self.assertTrue(self.calendar.is_symlink())
        self.assertFalse((self.home / "external").exists())
