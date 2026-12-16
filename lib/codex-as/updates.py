"""Best-effort stable Codex release checks for interactive account launches."""

from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
import fcntl
import os
import re
import stat
import subprocess
import sys
import time
from typing import Callable


TIMEOUT = 2
SOURCES = {"standalone", "brew", "npm"}
CHECK_INTERVAL = 20 * 3600
RETRY_INTERVAL = 5 * 60
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}")


def _version(value):
    return value if isinstance(value, str) and VERSION.fullmatch(value) else None


def _get(url):
    # Only the isolated worker imports the network stack. These public endpoints
    # require no account information and should never send us to another URL.
    import json
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    request = urllib.request.Request(url, headers={"User-Agent": "coding-agent-kit", "Accept": "application/json"})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=TIMEOUT) as response:
        limit = 2 * 1024 * 1024
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("oversized release metadata")
        return json.loads(raw)


def _release(source):
    if source == "brew":
        return _version(_get("https://formulae.brew.sh/api/cask/codex.json")["version"])
    release = _get("https://api.github.com/repos/openai/codex/releases/latest")
    tag = release["tag_name"]
    if release.get("draft") or release.get("prerelease") or not tag.startswith("rust-v"):
        return None
    latest = _version(tag.removeprefix("rust-v"))
    if latest and source == "npm":
        # As in Codex, wait for npm to carry the same complete release.
        package = _get("https://registry.npmjs.org/@openai/codex/latest")
        if package["version"] != latest or not all(package["dist"][key].strip() for key in ("integrity", "tarball")):
            return None
    return latest


def fetch(source):
    """Bound the entire check, including DNS, with one short-lived child."""
    env = {key: value for key, value in os.environ.items()
           if key.lower() in {"https_proxy", "no_proxy", "ssl_cert_dir", "ssl_cert_file"}}
    try:
        result = subprocess.run([sys.executable, "-I", "-B", "-S", __file__, source], env=env, cwd="/",
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                check=True, timeout=TIMEOUT)
        return _version(result.stdout.decode("ascii").removesuffix("\n"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@dataclass(frozen=True)
class Offer:
    latest: str
    dismiss: Callable[[], bool]


def _private(info):
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600)


def _check(path, metadata, source, current):
    try:
        record = metadata.read(path) or {}
    except ValueError:
        # Repair corrupt private JSON only. Never replace a link or an unsafe file.
        info = path.lstat()
        if not _private(info) or info.st_size > metadata.LIMIT:
            return None
        record = {}
    now = int(time.time())
    latest = _version(record.get("latest"))
    dismissed = _version(record.get("dismissed"))
    checked = record.get("checked_at")
    interval = CHECK_INTERVAL if latest else RETRY_INTERVAL
    # Only an explicit null records a failed check. A missing or invalid field is stale.
    valid = "latest" in record and record["latest"] == latest
    if not valid or type(checked) is not int or not 0 <= now - checked < interval:
        latest = fetch(source)
        record = {"latest": latest, "checked_at": now, "dismissed": dismissed}
        metadata.write(path, record)
    if not latest or latest == dismissed or tuple(map(int, latest.split("."))) <= current:
        return None

    def dismiss():
        with suppress(OSError, ValueError):
            if metadata.read(path) == record:
                return metadata.write(path, record | {"dismissed": latest})
        return False

    return Offer(latest, dismiss)


@contextmanager
def offer(config, metadata, source, current):
    """One prompt and update at a time per channel, even across accounts."""
    candidate = None
    with ExitStack() as stack:
        if source in SOURCES:
            # A stable sibling lock survives metadata.write's atomic replacement.
            with suppress(OSError, ValueError):
                path = metadata.directory(config, create=True, name="updates") / f"{source}.json"
                lock = path.with_suffix(".lock")
                fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
                stack.callback(os.close, fd)
                if _private(os.fstat(fd)):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    if os.path.samestat(os.fstat(fd), lock.lstat()):
                        candidate = _check(path, metadata, source, current)
        yield candidate


if __name__ == "__main__":
    if sys.version_info >= (3, 11) and len(sys.argv) == 2 and sys.argv[1] in SOURCES:
        with suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ImportError):
            if version := _release(sys.argv[1]):
                print(version)
                sys.exit(0)
    sys.exit(1)
