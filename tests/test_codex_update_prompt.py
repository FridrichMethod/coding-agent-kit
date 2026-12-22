"""Run a fake standalone Codex through the public launcher with a controlling terminal."""

import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_codex_guard as fixture


setUpModule = fixture.setUpModule


FAKE = r'''
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
version = Path(__file__).resolve().parents[1].name.split("-")[0]
with open(os.environ["FAKE_RECORD"], "a") as stream:
    print(json.dumps(dict(version=version, args=args, cwd=os.getcwd(), home=os.getenv("CODEX_HOME"),
                          sqlite=os.getenv("CODEX_SQLITE_HOME"), guarded="CODING_AGENT_KIT_GUARD" in os.environ)),
          file=stream)
if args == ["--version"]:
    print("codex-cli", os.getenv("REPORTED_VERSION", version))
elif args == ["update"]:
    if os.getenv("INTERRUPT"):
        import signal
        signum = getattr(signal, os.environ["INTERRUPT"])
        signal.signal(signum, lambda *unused: sys.exit(0))
        os.killpg(os.getpgrp(), signum)
        sys.exit(0)
    if os.getenv("FAIL_UPDATE"):
        sys.exit(7)
    link = Path(os.environ["CODEX_HOME"]) / "packages/standalone/current"
    link.unlink()
    link.symlink_to("releases/0.178.0-test")
else:
    print("native stdout")
    print("native stderr", file=sys.stderr)
    sys.exit(23)
'''


class Installations(fixture.Fixture):
    def test_detect_the_package_that_native_codex_would_update(self):
        npm = self.home / "lib/node_modules/@openai/codex/bin/codex.js"
        npm.parent.mkdir(parents=True)
        npm.touch()
        command = self.home / "bin/codex"
        command.parent.mkdir()
        command.symlink_to(npm)
        local = self.cwd / "node_modules/.bin/codex"
        local.parent.mkdir(parents=True)
        local.symlink_to(npm)
        for name in ("node", "npm"):
            (command.parent / name).touch(mode=0o755)
        with patch.dict(os.environ, {"PATH": str(command.parent)}, clear=True):
            self.assertEqual(fixture.check.update_source(self.config, command), "npm")
            for key, val in (("PATH", "/another/bin"), ("NPM_CONFIG_PREFIX", "/another"),
                             ("npm_config_prefix", "/another"), ("npm_config_user_agent", "bun/1.3"),
                             ("npm_execpath", "/opt/bun")):
                with self.subTest(key=key), patch.dict(os.environ, {key: val}):
                    self.assertIsNone(fixture.check.update_source(self.config, command))
            (command.parent / "node").unlink()
            self.assertIsNone(fixture.check.update_source(self.config, command))
            self.assertIsNone(fixture.check.update_source(self.config, local))
            self.assertIsNone(fixture.check.update_source(self.config, self.home / "custom/codex"))
            command.unlink()
            command.symlink_to(self.home / "node_modules/@openai/codex/bin/codex.js")
            self.assertIsNone(fixture.check.update_source(self.config, command))
            with patch.object(sys, "platform", "darwin"):
                for prefix in ("/opt/homebrew", "/usr/local"):
                    brew = Path(prefix) / "Caskroom/codex/0.178.0/codex-aarch64-apple-darwin"
                    link = Path(prefix) / "bin/codex"
                    with patch.object(Path, "resolve", lambda path: brew if path == link else path), \
                            patch("shutil.which", return_value=str(link.parent / "brew")) as which:
                        self.assertEqual(fixture.check.update_source(self.config, link), "brew")
                        self.assertIsNone(fixture.check.update_source(self.config, brew))
                        which.return_value = "/another/bin/brew"
                        self.assertIsNone(fixture.check.update_source(self.config, link))

    def test_a_linked_npm_prefix_is_the_installation_it_links_to(self):
        """fnm and nvm put a link to the selected Node version on PATH."""
        npm = self.home / "versions/v24/lib/node_modules/@openai/codex/bin/codex.js"
        npm.parent.mkdir(parents=True)
        npm.touch()
        real = self.home / "versions/v24/bin"
        real.mkdir()
        (real / "codex").symlink_to(npm)
        for name in ("node", "npm"):
            (real / name).touch(mode=0o755)
        prefix = self.home / "current"
        prefix.symlink_to(real.parent)
        with patch.dict(os.environ, {"PATH": str(prefix / "bin")}, clear=True):
            self.assertEqual(fixture.check.update_source(self.config, prefix / "bin/codex"), "npm")
            with patch.dict(os.environ, {"npm_config_prefix": "/another"}):
                self.assertIsNone(fixture.check.update_source(self.config, prefix / "bin/codex"))
        with patch.dict(os.environ, {"PATH": str(real)}, clear=True):
            self.assertIsNone(fixture.check.update_source(self.config, prefix / "bin/codex"))

    def test_a_standalone_installation_below_a_linked_home(self):
        """The visible link may name the home as HOME spells it or by its real path."""
        exe = self.root / "packages/standalone/releases/0.178.0-test/bin/codex"
        exe.parent.mkdir(parents=True)
        exe.touch(mode=0o755)
        (self.root / "packages/standalone/current").symlink_to("releases/0.178.0-test")
        (self.base / "linked").symlink_to(self.home)
        config = SimpleNamespace(home=self.base / "linked", codex_home=self.base / "linked/.codex")
        command = config.home / ".local/bin/codex"
        command.parent.mkdir(parents=True)
        for home in (config.codex_home, self.root):
            with self.subTest(home=home), patch.dict(os.environ, {}, clear=True):
                command.unlink(missing_ok=True)
                command.symlink_to(home / "packages/standalone/current/bin/codex")
                self.assertEqual(fixture.check.update_source(config, command), "standalone")
                command.unlink()
                command.symlink_to(home / "packages/standalone/releases/0.178.0-test/bin/codex")
                self.assertIsNone(fixture.check.update_source(config, command), "a pinned release")


class UpdatePrompt(unittest.TestCase):
    def setUp(self):
        kit = self.kit = fixture.GuardedLaunch()
        self.addCleanup(kit.doCleanups)
        kit.setUp()
        kit.credential("B", "fixture-B", "workspace-B")
        kit.configure('codex = "fixture-codex"\ncodex_home = "~/shared codex"\n')
        self.root = kit.home / "shared codex"
        kit.root.rename(self.root)
        self.config = self.root / "config.toml"
        (self.root / "auth.json").write_text("native login\n")
        releases = self.root / "packages/standalone/releases"
        for version in ("0.177.4", "0.178.0"):
            exe = releases / (version + "-test") / "bin/codex"
            exe.parent.mkdir(parents=True)
            exe.write_text(f"#!{sys.executable}\n" + FAKE)
            exe.chmod(0o700)
        current = releases.parent / "current"
        current.symlink_to("releases/0.177.4-test")
        directory = kit.home / ".local/bin"
        directory.mkdir(parents=True)
        (directory / "codex").symlink_to(current / "bin/codex")
        (directory / "fixture-codex").symlink_to(current / "bin/codex")
        self.env = {"HOME": str(kit.home), "PATH": f"{directory}:{Path(sys.executable).parent}:/usr/bin:/bin",
                    "TERM": "xterm", "NO_COLOR": "1", "CODEX_SQLITE_HOME": str(self.root),
                    "FAKE_RECORD": str(kit.record)}
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            self.env[name] = "http://127.0.0.1:9"
        kit.state.mkdir(parents=True, mode=0o700)
        kit.seed(kit.state / "updates/standalone.json",
                 {"checked_at": int(time.time()), "latest": "0.178.0", "dismissed": None})

    def launch(self, *args, reply=b"2\n", redirect=None, queued=b"", during_prompt=None, expected=23, attach=True):
        self.kit.record.unlink(missing_ok=True)
        master, slave = pty.openpty()
        if queued:
            os.write(master, queued)
        # Opening the slave again as a session leader gives this process its own /dev/tty.
        command = [self.kit.kit / "bin/codex-as", *args]
        if attach:
            program = "import os,sys; os.close(os.open(sys.argv[1], os.O_RDWR)); os.execv(sys.argv[2], sys.argv[2:])"
            command = [sys.executable, "-I", "-B", "-c", program, os.ttyname(slave), *command]
        else:
            # A session leader running Bash may re-open the terminal and acquire it.
            command = [sys.executable, "-I", "-B", "-S", self.kit.kit / "lib/codex-as/launch.py", *args]
        streams = dict.fromkeys(("stdin", "stdout", "stderr"), slave)
        if redirect:
            streams[redirect] = subprocess.DEVNULL
        process = subprocess.Popen(command, start_new_session=True, cwd=self.kit.cwd, env=self.env, **streams)
        out = bytearray()
        deadline = time.monotonic() + 10
        try:
            while time.monotonic() < deadline:
                if not select.select([master], [], [], 0.03)[0]:
                    # The child can write its last output between the wait and its exit.
                    if process.poll() is not None and not select.select([master], [], [], 0)[0]:
                        break
                    continue
                try:
                    data = os.read(master, 4096)
                except OSError:
                    break
                if not data:
                    break
                out.extend(data)
                if reply and b"Skip until next version" in out:
                    if during_prompt:
                        during_prompt()
                    os.write(master, reply)
                    reply = None
            code = process.wait(timeout=2)
        finally:
            os.close(slave)
            os.close(master)
            if process.poll() is None:
                process.kill()
                process.wait()
        text = out.decode(errors="replace")
        self.assertEqual(code, expected, text)
        for stream in ("stdout", "stderr"):
            if expected == 23 and stream != redirect:
                self.assertIn("native " + stream, text)
        return text, [json.loads(line) for line in self.kit.record.read_text().splitlines()]

    def test_update_uses_configured_root_then_starts_selected_account_with_new_binary(self):
        self.env["CODEX_HOME"] = str(self.root / "accounts/A")
        args = ["-m", "fixture-model"]
        text, calls = self.launch("--reserve-5h", "10", "A", *args, reply=b"1\n")
        self.assertIn("Update now", text)
        self.assertIn("0.178.0", text)
        self.assertEqual([c["args"] for c in calls[:-1]], [["--version"], ["update"], ["--version"]])
        _, update, probe, tui = calls
        self.assertEqual(update, dict(version="0.177.4", args=["update"], cwd="/", home=str(self.root),
                                      sqlite=None, guarded=False))
        self.assertEqual(probe["version"], "0.178.0")
        self.assertEqual(tui["version"], "0.178.0")
        self.assertEqual(tui["home"], str(self.root / "accounts/A"))
        self.assertEqual(tui["sqlite"], str(self.root))
        self.assertEqual(tui["cwd"], str(self.kit.cwd))
        self.assertTrue(tui["guarded"])
        self.assertEqual(tui["args"][-len(args):], args)
        self.assertIn("check_for_update_on_startup=false", tui["args"])
        self.assertEqual((self.root / "auth.json").read_text(), "native login\n")

    def test_interruption_stops_resume_even_when_the_updater_exits_zero(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(sig=sig), patch.dict(self.env, {"INTERRUPT": sig.name}):
                _, calls = self.launch("A", "resume", "--last", reply=b"1\n", expected=-sig)
                self.assertEqual([c["args"] for c in calls], [["--version"], ["update"]])

    def test_a_changed_reserve_policy_is_checked_again_after_the_prompt(self):
        def disable_hooks():
            self.config.write_text("[features]\nhooks = false\n")

        for choice in (b"2\n", b"1\n"):
            with self.subTest(choice=choice):
                self.config.write_text("")
                text, calls = self.launch("--reserve-5h", "10", "A", reply=choice, during_prompt=disable_hooks,
                                          expected=1)
                self.assertIn("turns the hooks feature off", text)
                self.assertTrue(all(c["args"] in (["--version"], ["update"]) for c in calls))

    def test_an_early_digit_cannot_turn_the_default_into_approval(self):
        for queued in (b"1", b"1\n"):
            with self.subTest(queued=queued):
                _, calls = self.launch("A", queued=queued, reply=b"\n")
                self.assertNotIn(["update"], [c["args"] for c in calls])

    def test_no_offer_for_a_pinned_executable_even_if_it_is_current(self):
        exe = (self.kit.home / ".local/bin/codex").resolve()
        self.kit.configure(f'codex = {json.dumps(str(exe))}\ncodex_home = "~/shared codex"\n')
        text, _ = self.launch("A")
        self.assertNotIn("Update now", text)
        self.kit.configure('codex_home = "~/shared codex"\n')
        visible = self.kit.home / ".local/bin/codex"
        visible.unlink()
        visible.symlink_to(exe)
        text, _ = self.launch("A")
        self.assertNotIn("Update now", text)

    def test_an_external_switch_during_the_prompt_does_not_update_the_replacement(self):
        def switch():
            current = self.root / "packages/standalone/current"
            current.unlink()
            current.symlink_to("releases/0.178.0-test")

        _, calls = self.launch("A", reply=b"1\n", during_prompt=switch)
        self.assertNotIn(["update"], [c["args"] for c in calls])
        self.assertEqual(calls[-1]["version"], "0.178.0")

    def test_no_offer_when_standard_launcher_points_elsewhere(self):
        link = self.kit.home / ".local/bin/codex"
        link.unlink()
        link.symlink_to(self.root / "packages/standalone/releases/0.178.0-test/bin/codex")
        text, calls = self.launch("A")
        self.assertNotIn("Update now", text)
        self.assertEqual(calls[-1]["version"], "0.177.4")

    def test_no_offer_when_installation_or_release_is_overridden(self):
        for key, value in (("REPORTED_VERSION", "0.177.4-alpha.1"), ("CODEX_RELEASE", "0.176.0"),
                           ("CODEX_INSTALL_DIR", "/alternate"),
                           ("CODEX_MANAGED_BY_NPM", ""), ("CODEX_INSTALL_DAEMON_ONLY", "1")):
            with self.subTest(key=key), patch.dict(self.env, {key: value}):
                text, _ = self.launch("A")
                self.assertNotIn("Update now", text)

    def test_only_explicit_update_or_dismiss_persists_across_launches(self):
        for reply in (b"2\n", b"\n", b"1x\n", b"\x04", b"3\n"):
            with self.subTest(reply=reply):
                text, calls = self.launch("A", reply=reply)
                self.assertIn("Update now", text)
                self.assertNotIn(["update"], [c["args"] for c in calls])
                self.assertEqual(calls[-1]["home"], str(self.root / "accounts/A"))
        text, calls = self.launch("B")
        self.assertNotIn("Update now", text)
        self.assertEqual(calls[-1]["home"], str(self.root / "accounts/B"))

    def test_failed_update_warns_and_keeps_the_original_launch(self):
        self.env["FAIL_UPDATE"] = "1"
        text, calls = self.launch("A", "resume", "--last", reply=b"1\n")
        self.assertEqual([c["args"] for c in calls].count(["update"]), 1)
        self.assertIn("may restart Codex's shared background server", text)
        self.assertIn("Codex update failed, though it may have been applied.", text)
        self.assertEqual(calls[-1]["version"], "0.177.4")
        self.assertEqual(calls[-1]["args"][-2:], ["resume", "--last"])

    def test_no_offer_for_commands_initial_prompts_or_opt_out(self):
        for args in (["exec", "--json", "run"], ["--help"], ["mcp", "list"], ["--", "initial prompt"],
                     ["resume", "--last", "initial prompt"]):
            with self.subTest(args=args):
                text, _ = self.launch("A", *args)
                self.assertNotIn("Update now", text)

    def test_any_local_config_layer_can_opt_out_of_the_update_check(self):
        self.launch("A", "mcp", "list")  # initialize the account without a prompt
        self.config.write_text("check_for_update_on_startup = true\n")
        for path in (self.root / "accounts/A/work.config.toml", self.root / "work.config.toml",
                     self.kit.etc / "requirements.toml", self.kit.cwd / ".codex/config.toml", self.config):
            with self.subTest(path=path):
                path.parent.mkdir(exist_ok=True)
                path.write_text("check_for_update_on_startup = false\n")
                text, _ = self.launch("A", "-p", "work")
                self.assertNotIn("Update now", text)
                path.unlink()

    def test_no_offer_with_a_redirected_stream_even_with_a_controlling_tty(self):
        for stream in ("stdin", "stdout", "stderr"):
            with self.subTest(stream=stream):
                text, _ = self.launch("A", redirect=stream)
                self.assertNotIn("Update now", text)

    def test_a_detached_pty_stays_quiet(self):
        text, _ = self.launch("A", attach=False)
        self.assertNotIn("codex-as:", text)

    def test_an_incomplete_file_copy_diagnoses_the_kit_and_still_launches(self):
        (self.kit.kit / "lib/codex-as/updates.py").unlink()
        text, _ = self.launch("A")
        self.assertIn(f"incomplete install at {self.kit.kit}", text)
        self.assertNotIn("Traceback", text)
