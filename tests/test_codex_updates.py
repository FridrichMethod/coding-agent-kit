"""Codex release offers with local fixtures, no native CLI or network."""

import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LIB = Path(__file__).resolve().parents[1] / "lib"
metadata = load(LIB / "coding-agent-kit/accounts.py")
updates = load(LIB / "codex-as/updates.py")
NOW = 1_800_000_000


class ReleaseOffers(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="codex updates "))).resolve()
        self.config = SimpleNamespace(state_dir=home / "state", secrets_dir=home / ".secrets")
        self.file = home / "state/updates/standalone.json"
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}, clear=True))
        self.clock = self.enterContext(patch("time.time", return_value=NOW))
        self.fetch = self.enterContext(patch.object(updates, "fetch", return_value="0.180.0"))

    def offer(self, current=(0, 179, 9), source="standalone"):
        return updates.offer(self.config, metadata, source, current)

    def test_skip_once_and_version_comparison_use_the_same_cache_for_twenty_hours(self):
        with self.offer() as first:
            self.assertIsNotNone(first)
            self.assertEqual(first.latest, "0.180.0")
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.file.parent.stat().st_mode & 0o777, 0o700)
        self.clock.return_value = NOW + 71999
        self.fetch.return_value = "0.180.1"
        with self.offer() as again, self.offer(source="brew") as cask:
            self.assertEqual(again.latest, "0.180.0")
            self.assertEqual(cask.latest, "0.180.1")
        for version in [(0, 180, 0), (0, 180, 1), (1, 0, 0)]:
            with self.offer(version) as offer:
                self.assertIsNone(offer)
        self.assertEqual(self.fetch.call_count, 2)
        self.clock.return_value += 1
        with self.offer() as refreshed:
            self.assertEqual(refreshed.latest, "0.180.1")

    def test_dismissal_survives_refresh_and_short_offline_retry(self):
        with self.offer() as first:
            self.assertIsNotNone(first)
            self.assertTrue(first.dismiss())
        with self.offer() as hidden:
            self.assertIsNone(hidden)
        self.clock.return_value += 72000
        self.fetch.return_value = None
        with self.offer() as offline:
            self.assertIsNone(offline)
        self.fetch.return_value = "0.180.0"
        self.clock.return_value += 299
        with self.offer() as backoff:
            self.assertIsNone(backoff)
        self.assertEqual(self.fetch.call_count, 2)
        self.clock.return_value += 1
        with self.offer() as unchanged:
            self.assertIsNone(unchanged)
        self.assertEqual(self.fetch.call_count, 3)
        self.clock.return_value += 72000
        self.fetch.return_value = "0.181.0"
        with self.offer() as newer:
            self.assertEqual(newer.latest, "0.181.0")

    def test_parallel_starts_skip_while_prompt_is_open_and_exceptions_release_lock(self):
        with self.assertRaisesRegex(ValueError, "caller"):
            with self.offer() as active:
                self.assertIsNotNone(active)
                with self.offer() as parallel:
                    self.assertIsNone(parallel)
                raise ValueError("caller")
        with self.offer() as another:
            self.assertEqual(another.latest, "0.180.0")
        self.assertEqual(self.fetch.call_count, 1)

    def test_recover_private_malformed_state_and_reject_invalid_versions(self):
        self.file.parent.mkdir(mode=0o700, parents=True)
        self.file.write_text('{"broken"')
        self.file.chmod(0o600)
        with self.offer() as recovered:
            self.assertIsNotNone(recovered)
            self.assertEqual(recovered.latest, "0.180.0")
        for latest, at in [("99.0.0", NOW + 1000), ("3.0.0\n", NOW), ("3.0.0-beta", NOW), ([], NOW)]:
            with self.subTest(latest=latest):
                metadata.write(self.file, {"latest": latest, "checked_at": at, "dismissed": None})
                with self.offer() as valid:
                    self.assertEqual(valid.latest, "0.180.0")
        metadata.write(self.file, {"checked_at": NOW})
        with self.offer() as missing:
            self.assertIsNotNone(missing)
        self.assertEqual(self.fetch.call_count, 6)

    def test_unsafe_cache_and_lock_unchanged_and_never_used(self):
        self.file.parent.mkdir(mode=0o700, parents=True)
        target = self.config.state_dir / "target"
        target.write_text('{"latest":"99.0.0","checked_at":1800000000}')
        target.chmod(0o600)
        for path in (self.file, self.file.with_suffix(".lock")):
            path.unlink(missing_ok=True)
            path.symlink_to(target)
            with self.offer() as blocked:
                self.assertIsNone(blocked)
            self.assertTrue(path.is_symlink())
            path.unlink()
            path.write_text("unsafe")
            path.chmod(0o644)
            with self.offer() as blocked:
                self.assertIsNone(blocked)
            self.assertEqual(path.read_text(), "unsafe")
            path.unlink()
        self.file.parent.chmod(0o755)
        with self.offer() as blocked:
            self.assertIsNone(blocked)
        self.fetch.assert_not_called()

    def test_discovery_and_dismissal_write_failures_do_not_abort_the_session(self):
        with patch.object(metadata, "write", side_effect=OSError("full")), self.offer() as unavailable:
            self.assertIsNone(unavailable)
        with self.offer() as available, patch.object(metadata, "write", side_effect=OSError("full")):
            self.assertIsNotNone(available)
            self.assertFalse(available.dismiss())


class ReleaseLookup(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="release check "))).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "GH_TOKEN": "fake"}, clear=True))

    def release(self, source, tag="rust-v0.180.0", *, cask=None, npm=None, **flags):
        data = {"https://api.github.com/repos/openai/codex/releases/latest": {"tag_name": tag, **flags},
                "https://formulae.brew.sh/api/cask/codex.json": cask,
                "https://registry.npmjs.org/@openai/codex/latest": npm}

        def serve(request, **kwargs):
            self.assertFalse(request.has_header("Authorization"))
            return io.BytesIO(json.dumps(data[request.full_url]).encode())

        with patch("urllib.request.OpenerDirector.open", side_effect=serve):
            return updates._release(source)

    def test_offer_only_a_published_stable_codex_version(self):
        self.assertEqual(self.release("standalone"), "0.180.0")
        for tag in ["0.180.0", "rust-v0.180.0-alpha.1", "rust-v99.0.0\n", "rust-v0.01.2"]:
            self.assertIsNone(self.release("standalone", tag))
        for flag in ("prerelease", "draft"):
            self.assertIsNone(self.release("standalone", **{flag: True}))
        self.assertEqual(self.release("brew", cask={"version": "0.179.8"}), "0.179.8")
        with self.assertRaises(ValueError):
            self.release("brew", cask={"version": "0.180.1", "body": "x" * 2200000})

    def test_npm_must_be_ready_and_match_the_stable_release(self):
        dist = {"tarball": "fixture.tgz", "integrity": "sha512-fixture"}
        published = {"version": "0.180.0", "dist": dist}
        self.assertEqual(self.release("npm", npm=published), "0.180.0")
        self.assertIsNone(self.release("npm", npm=published | {"version": "0.179.9"}))
        for key in dist:
            self.assertIsNone(self.release("npm", npm=published | {"dist": dist | {key: ""}}))

    def test_isolated_worker_stops_at_deadline_and_contains_bad_responses(self):
        # Keep the real child, with a fake HTTP transport and no sockets.
        script = self.home / "probe.py"
        script.write_text(f"""
import io, os, runpy, sys, time, urllib.request

def offline(event, args):
    if event.startswith("socket."):
        raise AssertionError(event)

def serve(*args, **kwargs):
    if sys.argv[1] == "brew":
        time.sleep(10)
    if sys.argv[1] == "npm":
        return io.BytesIO(b'bad metadata')
    return io.BytesIO(b'{{"tag_name":"rust-v0.180.0"}}')

sys.addaudithook(offline)
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
assert "GH_TOKEN" not in os.environ and not sys.stdin.read(1)
urllib.request.OpenerDirector.open = serve
runpy.run_path({updates.__file__!r}, run_name="__main__")
""")
        with patch.object(updates, "__file__", str(script)):
            with patch.object(updates, "TIMEOUT", 30):  # a loaded host starts Python slowly
                self.assertEqual(updates.fetch("standalone"), "0.180.0")
                self.assertIsNone(updates.fetch("npm"))
            started = time.monotonic()
            with patch.object(updates, "TIMEOUT", 0.3):
                self.assertIsNone(updates.fetch("brew"))
            self.assertLess(time.monotonic() - started, 3)
