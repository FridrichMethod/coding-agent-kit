"""Kit configuration, launcher location and metadata queries.

Loader cases run in process. Launcher cases run the real scripts from kit
copies in a temporary HOME, with fake codex and claude that only record.
"""

import base64
from contextlib import contextmanager
import dataclasses
from decimal import Decimal
import errno
import grp
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from test_codex_as import ENV_CONFLICTS, KIT_KNOBS


ROOT = Path(__file__).resolve().parents[1]
URL = "https://github.com/FridrichMethod/coding-agent-kit/blob/main/docs/account-launchers.md"
CONFIGURATION = ("Configuration: ${XDG_CONFIG_HOME:-~/.config}/coding-agent-kit/config.toml; "
                 "--show-config prints the effective values.")
INVALID = "{tool}: invalid account name (ASCII letters, digits, _ or -; no leading -).\n"
NOT_OPTION = "{tool}: {word} is not a {tool} option; native options go after NAME ({tool} NAME {word} ...)\n"
# Dash words the native CLIs use; in argument 1 none is a kit option.
NATIVE_DASH_WORDS = ("-c", "-p", "-m", "-r", "-n", "-s", "-C", "-x", "-")
VERSION_FLAGS = ("--version", "-V", "-v")


def release(root=ROOT):
    """The kit release: the first heading of CHANGELOG.md, which must be ## X.Y.Z."""
    return changelog_release((root / "CHANGELOG.md").read_text())


def changelog_release(text):
    """The release a CHANGELOG.md text names in its first heading, which must be ## X.Y.Z."""
    heading = next(line for line in text.splitlines() if line.startswith("## "))
    match = re.fullmatch(r"## (\d+\.\d+\.\d+)", heading)
    if not match:
        raise AssertionError(f"the first CHANGELOG.md heading is not ## X.Y.Z: {heading!r}")
    return match.group(1)


def launcher_versions(text, tool):
    """Every value a launcher's text gives its release literal, _codex_as_version or _claude_as_version."""
    return re.findall(rf"^_{tool.replace('-', '_')}_version=(.*)$", text, re.M)


def release_tag_checks(root, wanted=None, *, head_tags=False):
    """(tag, source, release) triples whose tag must be v plus the release.

    Every tag is read against HEAD, never the work tree. WANTED, a tag about
    to be created, goes on HEAD, as git tag puts it there: it is paired with
    the release of the CHANGELOG.md and of each launcher literal committed in
    HEAD, so a bump written or staged but not committed fails it. HEAD_TAGS,
    which only CI's run on a pushed tag sets, adds each vX.Y.Z tag already on
    HEAD, paired with HEAD's CHANGELOG.md. Without it a wrong tag, which
    stays for good, would refuse the commit of the patch that fixes it. Only
    ROOT's own Git work tree (not a directory inside another repository) has
    a HEAD to tag."""
    if wanted is None and not head_tags:
        return []
    if not (root / ".git").exists():
        if wanted is not None:
            raise AssertionError(f"{wanted} would go on a commit, but {root} is not a Git work tree of its own")
        return []
    # A pre-commit hook inherits GIT_DIR, GIT_INDEX_FILE and friends from the outer commit.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}

    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], env=env,
                              capture_output=True, text=True, check=True).stdout

    tags = []
    if head_tags:
        tags = [tag for tag in git("tag", "--points-at", "HEAD").split() if re.fullmatch(r"v\d+\.\d+\.\d+", tag)]
    if wanted is None and not tags:
        return []
    committed = changelog_release(git("show", "HEAD:CHANGELOG.md"))
    checks = [(tag, "HEAD:CHANGELOG.md", committed) for tag in tags]
    if wanted is not None:
        checks.append((wanted, "HEAD:CHANGELOG.md", committed))
        for tool in TOOLS:
            found = launcher_versions(git("show", f"HEAD:bin/{tool}"), tool)
            if len(found) != 1:
                variable = "_" + tool.replace("-", "_") + "_version"
                raise AssertionError(f"HEAD:bin/{tool} must set {variable} once, so {wanted} has a release to name")
            checks.append((wanted, f"HEAD:bin/{tool}", found[0]))
    return checks


TOOLS = ("codex-as", "claude-as")
CLAUDE_TOKEN = "sk-ant-oat01-" + "fabricated-config-claude-" * 3
OPENAI_KEY = "sk-proj-" + "fabricated-config-openai-" * 3
DEFAULTS_FILE = 'codex = "codex"\nclaude = "claude"\ncodex_home = "~/.codex"\nsecrets_dir = "~/.secrets"\n'
# Reserves that resolve off everywhere: no launch may change.
OFF_TABLES = ('[usage_reserve]\nfive_hour = "off"\nweekly = "off"\n'
              '[usage_reserve.codex_accounts.A]\nfive_hour = "off"\n'
              '[usage_reserve.claude_accounts.work]\nweekly = "off"\n')
SPEC_RESERVES = ('[usage_reserve]\nfive_hour = 20\nweekly = 30\n'
                 '[usage_reserve.codex_accounts.borrowed]\nweekly = 40\n'
                 '[usage_reserve.claude_accounts.borrowed]\nweekly = 40\n')
ACCOUNT_NAME = "invalid account name (ASCII letters, digits, _ or -; no leading -)."
PERCENT = 'must be a number from 0 through 100, or "off".'
# Records argv and environment, never a token; one JSON line per run.
FAKE = r'''
import hashlib, json, os, sys
if sys.argv[1:] == ["--version"]:
    print(VERSION)
    sys.exit(0)
env = dict(os.environ)
token = env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
record = {"argv": sys.argv, "env": env, "cwd": os.getcwd(), "umask": os.umask(0o077),
          "token": token and hashlib.sha256(token.encode()).hexdigest()}
with open(os.environ["FAKE_RECORD"], "a") as stream:
    stream.write(json.dumps(record) + "\n")
print("stdout sentinel")
'''
PACKAGES = (  # a link-farm package's paths (from the package root) and the kit files they link to
    ("coding-agent-kit/.local/bin/codex-as", "bin/codex-as"),
    *((f"coding-agent-kit/.local/lib/codex-as/{name}.py", f"lib/codex-as/{name}.py")
      for name in ("launch", "check", "layout", "handoff")),
    ("coding-agent-kit/.local/share/bash-completion/completions/codex-as", "completions/bash/codex-as"),
    ("coding-agent-kit/.oh-my-zsh/custom/completions/_codex-as", "completions/zsh/_codex-as"),
    ("coding-agent-kit/.local/bin/claude-as", "bin/claude-as"),
    ("coding-agent-kit/.local/lib/claude-as/launch.py", "lib/claude-as/launch.py"),
    ("coding-agent-kit/.local/share/bash-completion/completions/claude-as", "completions/bash/claude-as"),
    ("coding-agent-kit/.oh-my-zsh/custom/completions/_claude-as", "completions/zsh/_claude-as"),
)

spec = importlib.util.spec_from_file_location("kit_config_under_test", ROOT / "lib/coding-agent-kit/config.py")
config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config)


def private_group(gid):
    """The documented rule: the user's login group in the password database, named after the user,
    with no other members, neither listed nor accounts whose primary group it is."""
    me = pwd.getpwuid(os.getuid())
    try:
        group = grp.getgrgid(gid)
    except KeyError:
        return False
    return (gid == me.pw_gid and group.gr_name == me.pw_name and set(group.gr_mem) <= {me.pw_name}
            and not any(entry.pw_gid == gid and entry.pw_uid != os.getuid() for entry in pwd.getpwall()))


def owned_by(uid, real, only=None):
    """A stand-in for os.fstat or os.lstat that reports UID as the owner (of ONLY, when given)."""
    def fake(target, *args, **kwargs):
        info = real(target, *args, **kwargs)
        if only is not None and Path(target) != only:
            return info
        values = list(info[:10])
        values[4] = uid
        return os.stat_result(values)
    return fake


@contextmanager
def upg(gid, members=(), primary=(), login=None):
    """GID as the fixture user's own group, with these listed members and these other uids
    whose primary group it is; the user's login group is LOGIN, by default GID."""
    user = pwd.struct_passwd(("fixture-user", "x", os.getuid(), gid if login is None else login, "", "/", "/bin/sh"))
    others = [pwd.struct_passwd((f"other-{uid}", "x", uid, gid, "", "/", "/bin/sh")) for uid in primary]
    group = grp.struct_group(("fixture-user", "x", gid, list(members)))
    with patch.object(config.pwd, "getpwuid", return_value=user), \
         patch.object(config.pwd, "getpwall", return_value=[user, *others]), \
         patch.object(config.grp, "getgrgid", return_value=group):
        yield


def shared_group(gid):
    """A patch that makes GID a shared group with another member."""
    return patch.object(config.grp, "getgrgid", return_value=grp.struct_group(("staff", "x", gid, ["colleague"])))


def install(target, parts=("bin", "lib", "docs")):
    """A kit copy: what a checkout provides."""
    for part in parts:
        shutil.copytree(ROOT / part, target / part)
    return target


def write(path, text, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text) if isinstance(text, bytes) else path.write_text(text)
    path.chmod(mode)
    return path


def snapshot(top, skip=()):
    """Every path below TOP: type, mode, link text and content hash, without following links."""
    result = {}
    for directory, names, files in os.walk(top):
        names[:] = [name for name in names if os.path.relpath(os.path.join(directory, name), top) not in skip]
        for name in (*names, *files):
            path = Path(directory, name)
            info = path.lstat()
            entry = [stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode)]
            if path.is_symlink():
                entry.append(os.readlink(path))
            elif stat.S_ISREG(info.st_mode):
                entry.append(hashlib.sha256(path.read_bytes()).hexdigest())
            result[str(path.relative_to(top))] = entry
    return result


class Loader(unittest.TestCase):
    def setUp(self):
        # The directories the cases create are checked too; keep them independent of the caller's umask.
        self.addCleanup(os.umask, os.umask(0o022))
        self.tmp = tempfile.TemporaryDirectory(prefix="kit-config-test-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.home = self.base / "home with spaces"
        self.home.mkdir(mode=0o700)
        self.file = self.home / ".config/coding-agent-kit/config.toml"
        self.environ = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}

    def load(self, **env):
        with patch.dict(os.environ, self.environ | env, clear=True):
            return config.load()

    def fails(self, **env):
        with self.assertRaises(config.ConfigError) as caught:
            self.load(**env)
        message = str(caught.exception)
        self.assertNotIn("\n", message)
        return message

    def test_missing_file_gives_the_defaults(self):
        loaded = self.load()
        self.assertEqual((loaded.file, loaded.source, loaded.warnings), (self.file, "not found; defaults", ()))
        self.assertEqual((loaded.codex, loaded.claude), ("codex", "claude"))
        # The same Path spellings as the launchers before configuration: HOME / ".codex".
        self.assertEqual(str(loaded.codex_home), str(Path(str(self.home)) / ".codex"))
        self.assertEqual(str(loaded.secrets_dir), str(Path(str(self.home)) / ".secrets"))
        self.assertEqual(loaded.home, self.home)

    def test_explicit_defaults_equal_no_file(self):
        missing = self.load()
        for text in (DEFAULTS_FILE, DEFAULTS_FILE.replace('"~/', '"~//').replace('" ', '/" '),
                     f'codex_home = "{self.home}//.codex/"\nsecrets_dir = "{self.home}/./.secrets"\n'):
            with self.subTest(text=text):
                write(self.file, text)
                found = self.load()
                self.assertEqual(found.source, "found")
                for key in ("home", "codex", "claude", "codex_home", "secrets_dir", "warnings"):
                    self.assertEqual(str(getattr(found, key)), str(getattr(missing, key)), key)

    def test_location_precedence(self):
        xdg = self.base / "xdg config"
        explicit = write(self.base / "explicit.toml", 'codex = "from-explicit"\n')
        write(xdg / "coding-agent-kit/config.toml", 'codex = "from-xdg"\n')
        write(self.file, 'codex = "from-home"\n')
        self.assertEqual(self.load(XDG_CONFIG_HOME=str(xdg)).codex, "from-xdg")
        # A relative XDG_CONFIG_HOME is ignored, as the XDG specification says.
        for value in ("relative/xdg", ""):
            self.assertEqual(self.load(XDG_CONFIG_HOME=value).codex, "from-home")
        loaded = self.load(XDG_CONFIG_HOME=str(xdg), CODING_AGENT_KIT_CONFIG=str(explicit))
        self.assertEqual((loaded.codex, loaded.file, loaded.source),
                         ("from-explicit", explicit, "from CODING_AGENT_KIT_CONFIG"))
        self.assertEqual(self.load(CODING_AGENT_KIT_CONFIG="").codex, "from-home")

    def test_state_dir_follows_an_absolute_xdg_state_home(self):
        # The account metadata cache; not a key, so a configuration file cannot move it.
        default = self.home / ".local/state/coding-agent-kit"
        self.assertEqual(self.load().state_dir, default)
        state = self.base / "xdg state"
        self.assertEqual(self.load(XDG_STATE_HOME=str(state)).state_dir, state / "coding-agent-kit")
        for value in ("relative/state", ""):
            self.assertEqual(self.load(XDG_STATE_HOME=value).state_dir, default)
        write(self.file, 'state_dir = "/elsewhere"\n')
        loaded = self.load()
        self.assertEqual((loaded.state_dir, loaded.warnings), (default, (f"{self.file}: unknown key state_dir ignored",)))

    def test_explicit_file_must_be_absolute_and_exist(self):
        self.assertEqual(self.fails(CODING_AGENT_KIT_CONFIG="relative.toml"),
                         "relative.toml: CODING_AGENT_KIT_CONFIG must be an absolute path.")
        missing = self.base / "missing.toml"
        self.assertEqual(self.fails(CODING_AGENT_KIT_CONFIG=str(missing)),
                         f"{missing}: not found (CODING_AGENT_KIT_CONFIG).")
        self.assertEqual(self.fails(CODING_AGENT_KIT_CONFIG=str(self.base)), f"{self.base}: not a regular file.")

    def test_symlinks_resolving_or_dangling(self):
        target = write(self.base / "linked target.toml", 'claude = "claude-limited"\n')
        self.file.parent.mkdir(parents=True)
        self.file.symlink_to(target)
        self.assertEqual((self.load().claude, self.load().source), ("claude-limited", "found"))
        target.unlink()
        self.assertEqual(self.fails(), f"{self.file}: dangling symlink.")
        explicit = self.base / "explicit link.toml"
        explicit.symlink_to(self.base / "nowhere.toml")
        self.assertEqual(self.fails(CODING_AGENT_KIT_CONFIG=str(explicit)), f"{explicit}: dangling symlink.")
        # A dangling directory on the way, like a stowed ~/.config whose target is gone.
        shutil.rmtree(self.home / ".config")
        (self.home / ".config").symlink_to(self.base / "gone", target_is_directory=True)
        self.assertEqual(self.fails(), f"{self.file}: dangling symlink {self.home / '.config'}.")

    def test_umask_matrix(self):
        for umask in (0o002, 0o022, 0o077):
            with self.subTest(umask=oct(umask)):
                self.file.unlink(missing_ok=True)
                self.file.parent.mkdir(parents=True, exist_ok=True)
                previous = os.umask(umask)
                try:
                    self.file.write_text('codex_home = "~/elsewhere"\n')
                finally:
                    os.umask(previous)
                info = self.file.stat()
                self.assertEqual(stat.S_IMODE(info.st_mode), 0o666 & ~umask)
                if info.st_mode & stat.S_IWGRP and not private_group(info.st_gid):
                    self.assertEqual(self.fails(), f"{self.file}: group-writable, and the group is not your private group.")
                else:
                    self.assertEqual(self.load().codex_home, self.home / "elsewhere")

    def test_group_write_only_for_the_private_group(self):
        write(self.file, 'codex = "codex"\n', 0o660)
        gid = self.file.stat().st_gid
        for name, members, login_gid, accepted in (
                ("fixture-user", [], gid, True), ("fixture-user", ["fixture-user"], gid, True),
                ("fixture-user", ["fixture-user", "colleague"], gid, False), ("staff", [], gid, False),
                ("fixture-user", [], gid + 1, False), (None, [], gid, False)):
            with self.subTest(name=name, members=members, login=login_gid == gid):
                group = grp.struct_group((name, "x", gid, members)) if name else None
                user = SimpleNamespace(pw_name="fixture-user", pw_gid=login_gid)
                with patch.object(config.pwd, "getpwuid", return_value=user), \
                     patch.object(config.pwd, "getpwall", return_value=[]), \
                     patch.object(config.grp, "getgrgid", return_value=group, side_effect=None if name else KeyError(gid)):
                    if accepted:
                        self.assertEqual(self.load().source, "found")
                    else:
                        self.assertIn("group-writable", self.fails())
        # newgrp and sg change the real gid, not the login group in the password database, nor who
        # is in the group: the login group decides, whatever id -g says in that shell.
        for real_gid, login_gid, accepted in ((gid + 1, gid, True), (gid, gid + 1, False)):
            with self.subTest(real=real_gid == gid, login=login_gid == gid), upg(gid, login=login_gid), \
                 patch.object(config.os, "getgid", return_value=real_gid):
                if accepted:
                    self.assertEqual(self.load().source, "found")
                else:
                    self.assertEqual(self.fails(), f"{self.file}: group-writable, and the group is not your private group.")
        # An account whose primary group it is never shows in the member list (OpenSSH checks
        # the password database the same way); another entry with your own uid is you.
        for primary, accepted in (((os.getuid(),), True), ((os.getuid() + 1,), False)):
            with self.subTest(primary=primary), upg(gid, primary=primary):
                if accepted:
                    self.assertEqual(self.load().source, "found")
                else:
                    self.assertEqual(self.fails(), f"{self.file}: group-writable, and the group is not your private group.")
        self.file.chmod(0o640)  # Group-readable is fine whatever the group.
        with shared_group(gid):
            self.assertEqual(self.load().source, "found")

    def test_group_write_with_an_access_acl_is_refused(self):
        acl = f"{self.file}: group-writable with an access ACL; remove the ACL (setfacl -b) or the group write (chmod g-w)."
        write(self.file, 'codex = "codex"\n', 0o664)
        gid = self.file.stat().st_gid
        # Whatever the host: os.listxattr names the ACL, is missing (macOS) or the file system has no xattrs.
        for listing, expected in ((["user.other"], None), (["system.posix_acl_access"], acl), (["system.nfs4_acl"], acl),
                                  (AttributeError("listxattr"), None), (OSError(errno.ENOTSUP, "Not supported"), None),
                                  (OSError(errno.EIO, "Input/output error"), f"{self.file}: cannot be checked (Input/output error).")):
            raises = isinstance(listing, Exception)
            with self.subTest(listing=listing), upg(gid), \
                 patch.object(config.os, "listxattr", create=True, side_effect=listing if raises else None,
                              return_value=None if raises else listing):
                if expected is None:
                    self.assertEqual(self.load().source, "found")
                else:
                    self.assertEqual(self.fails(), expected)
        self.file.chmod(0o644)  # Without group write the ACL mask grants no one write access.
        with upg(gid), patch.object(config.os, "listxattr", create=True, return_value=["system.posix_acl_access"]):
            self.assertEqual(self.load().source, "found")

    @unittest.skipUnless(shutil.which("setfacl") and hasattr(os, "listxattr"), "needs setfacl and os.listxattr")
    def test_real_access_acls_are_refused(self):
        acl = "group-writable with an access ACL; remove the ACL (setfacl -b) or the group write (chmod g-w)."
        write(self.file, 'codex = "codex"\n', 0o644)
        gid = self.file.stat().st_gid

        def setfacl(*args):
            result = subprocess.run(["setfacl", *map(str, args)], capture_output=True, text=True)
            if result.returncode:
                self.skipTest("no ACL support here: " + result.stderr.strip())

        # A named group entry on a 0644 file: the group bits now show the mask, rw.
        setfacl("-m", "g:0:rw", self.file)
        self.assertTrue(self.file.stat().st_mode & stat.S_IWGRP)
        with upg(gid):
            self.assertEqual(self.fails(), f"{self.file}: {acl}")
            setfacl("-b", self.file)
            self.file.chmod(0o664)  # the plain user private group file still loads
            self.assertEqual(self.load().source, "found")
            # A default ACL on the directory gives every new file such an entry, even under umask 022.
            self.file.unlink()
            setfacl("-d", "-m", "g:0:rwX", self.file.parent)
            self.file.write_text('codex = "codex"\n')
            self.assertEqual(self.fails(), f"{self.file}: {acl}")
            # An access ACL on a directory on the way lets that group replace the file.
            setfacl("-k", self.file.parent)
            setfacl("-b", self.file)
            self.file.chmod(0o644)
            setfacl("-m", "g:0:rwx", self.file.parent)
            self.assertEqual(self.fails(), f"{self.file}: directory {self.file.parent}: {acl}")

    def test_other_writable_and_foreign_owner_are_refused(self):
        write(self.file, 'codex = "codex"\n', 0o606)
        self.assertEqual(self.fails(), f"{self.file}: writable by other users.")
        self.file.chmod(0o644)
        with patch.object(config.os, "fstat", side_effect=owned_by(os.getuid() + 1, os.fstat)):
            self.assertEqual(self.fails(), f"{self.file}: owned by another user.")
        with patch.object(config.os, "fstat", side_effect=owned_by(0, os.fstat)):
            self.assertEqual(self.load().source, "found")

    def test_a_file_in_the_way_means_no_configuration(self):
        # No configuration file can exist below a regular file (ENOTDIR): the defaults, as without one.
        write(self.home / ".config", "not a directory\n")
        self.assertEqual((self.load().source, self.load().codex_home), ("not found; defaults", self.home / ".codex"))
        xdg = write(self.base / "xdg file", "not a directory\n")
        self.assertEqual(self.load(XDG_CONFIG_HOME=str(xdg)).source, "not found; defaults")
        explicit = xdg / "config.toml"
        self.assertEqual(self.fails(CODING_AGENT_KIT_CONFIG=str(explicit)), f"{explicit}: not found (CODING_AGENT_KIT_CONFIG).")

    def test_other_open_errors_fail_closed(self):
        # A file may be there: never the defaults, which would ignore a configured location.
        write(self.file, 'codex_home = "~/elsewhere"\n')
        if os.geteuid() != 0:
            for locked in (self.file, self.home / ".config"):
                with self.subTest(locked=locked.name):
                    mode = stat.S_IMODE(locked.stat().st_mode)
                    locked.chmod(0)
                    try:
                        self.assertEqual(self.fails(), f"{self.file}: cannot be opened (Permission denied).")
                    finally:
                        locked.chmod(mode)
        self.file.unlink()
        self.file.symlink_to(self.file.name)
        self.assertEqual(self.fails(), f"{self.file}: cannot be opened (Too many levels of symbolic links).")

    def test_a_fifo_is_refused_without_blocking(self):
        self.file.parent.mkdir(parents=True)
        os.mkfifo(self.file)
        # A blocking open waits for a writer forever: load in a child with a deadline.
        code = ("import importlib.util, sys\n"
                "spec = importlib.util.spec_from_file_location('config', sys.argv[1])\n"
                "config = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(config)\n"
                "try:\n    config.load()\nexcept config.ConfigError as error:\n    print(error)\n")
        result = subprocess.run([sys.executable, "-I", "-B", "-c", code, ROOT / "lib/coding-agent-kit/config.py"],
                                env=self.environ, capture_output=True, text=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout), (0, f"{self.file}: not a regular file.\n"), result.stderr)

    def test_directories_on_the_way_must_not_let_others_replace_the_file(self):
        write(self.file, 'codex = "codex"\n')
        directory, gid = self.file.parent, self.file.stat().st_gid
        shared = f"{self.file}: directory {directory}: group-writable, and the group is not your private group."
        for mode, expected in ((0o770, shared), (0o707, f"{self.file}: directory {directory}: writable by other users."),
                               (0o1777, None), (0o750, None)):
            with self.subTest(mode=oct(mode)), shared_group(gid):
                directory.chmod(mode)
                if expected is None:  # sticky like /tmp, or not writable by others
                    self.assertEqual(self.load().source, "found")
                else:
                    self.assertEqual(self.fails(), expected)
        directory.chmod(0o755)
        # Up to and including HOME; its parent is not checked for a file below HOME.
        for place, checked in ((self.home, True), (self.base, False)):
            with self.subTest(place=place.name), shared_group(gid):
                mode = stat.S_IMODE(place.stat().st_mode)
                place.chmod(0o770)
                try:
                    if checked:
                        self.assertEqual(self.fails(), shared.replace(f"directory {directory}:", f"directory {place}:"))
                    else:
                        self.assertEqual(self.load().source, "found")
                finally:
                    place.chmod(mode)
        # Ubuntu: umask 002 and the user private group make 0775 directories and a 0664 file.
        for place in (self.home / ".config", directory):
            place.chmod(0o775)
        self.file.chmod(0o664)
        with upg(gid):
            self.assertEqual(self.load().source, "found")
        with upg(gid, primary=(os.getuid() + 1,)):
            self.assertEqual(self.fails(), f"{self.file}: group-writable, and the group is not your private group.")
        self.file.chmod(0o644)
        with upg(gid, primary=(os.getuid() + 1,)):
            self.assertEqual(self.fails(), shared)
        # A newgrp or sg shell has another real gid; the login group in the password database still
        # decides, for the file and the directories alike.
        for mode, refused in ((0o664, f"{self.file}: group-writable, and the group is not your private group."),
                              (0o644, shared)):
            self.file.chmod(mode)
            with self.subTest(file=oct(mode)):
                with upg(gid), patch.object(config.os, "getgid", return_value=gid + 1):
                    self.assertEqual(self.load().source, "found")
                with upg(gid, login=gid + 1), patch.object(config.os, "getgid", return_value=gid):
                    self.assertEqual(self.fails(), refused)
        # Ownership alone from here: without group write, the host's own groups (macOS users share
        # staff) cannot decide the outcome.
        for place in (self.home / ".config", directory):
            place.chmod(0o755)
        with patch.object(config.os, "lstat", side_effect=owned_by(os.getuid() + 1, os.lstat, directory)):
            self.assertEqual(self.fails(), f"{self.file}: directory {directory}: owned by another user.")
        with patch.object(config.os, "lstat", side_effect=owned_by(0, os.lstat, directory)):
            self.assertEqual(self.load().source, "found")

    def test_the_accounts_are_listed_once_per_load(self):
        # Listing every account can be slow on a directory service: once per run, not per place.
        write(self.file, 'codex = "codex"\n', 0o664)
        for place in (self.home / ".config", self.file.parent):
            place.chmod(0o775)  # Ubuntu: three group-writable places in the user private group
        with upg(self.file.stat().st_gid):
            for run in (1, 2):
                self.assertEqual(self.load().source, "found")
                self.assertEqual(config.pwd.getpwall.call_count, run)  # and never kept across loads

    def test_a_symlinked_home_stops_the_walk_at_its_resolved_path(self):
        # HOME -> groups/lab/u, as with NFS or automount links: the shared directories above the
        # real home are not checked, whichever spelling the location uses.
        real = self.base / "groups/lab/u"
        write(real / ".config/coding-agent-kit/config.toml", 'codex = "from-real-home"\n', 0o644)
        real.chmod(0o700)
        (self.base / "groups/lab").chmod(0o770)
        home = self.base / "home link"
        home.symlink_to(real, target_is_directory=True)
        with shared_group(real.stat().st_gid):
            for env in ({}, {"XDG_CONFIG_HOME": str(real / ".config")}):
                with self.subTest(xdg=bool(env)):
                    self.assertEqual(self.load(HOME=str(home), **env).codex, "from-real-home")
        # The HOME link itself is on the way as written, so it must be yours or root's.
        with patch.object(config.os, "lstat", side_effect=owned_by(os.getuid() + 1, os.lstat, home)):
            self.assertEqual(self.fails(HOME=str(home)),
                             f"{home}/.config/coding-agent-kit/config.toml: symlink {home}: owned by another user.")

    def test_symlinks_and_resolved_directories_on_the_way(self):
        # A stowed file: config.toml -> a checkout you own; the checkout's directories count too.
        checkout = self.home / "pkgs/kit"
        target = write(checkout / "config.toml", 'codex = "from-checkout"\n', 0o644)
        self.file.parent.mkdir(parents=True)
        self.file.symlink_to(os.path.relpath(target, self.file.parent))
        gid = target.stat().st_gid
        self.assertEqual(self.load().codex, "from-checkout")
        checkout.chmod(0o775)
        with upg(gid):
            self.assertEqual(self.load().codex, "from-checkout")
        with shared_group(gid):
            self.assertEqual(self.fails(), f"{self.file}: directory {checkout}: group-writable, and the group is not your private group.")
        checkout.chmod(0o755)
        # A symlink on the way must be yours or root's: whoever owns it chooses the file.
        xdg = self.home / "xdg"
        xdg.symlink_to(".config", target_is_directory=True)
        for link, env in ((self.file, {}), (xdg, {"XDG_CONFIG_HOME": str(xdg)})):
            path = xdg / "coding-agent-kit/config.toml" if env else self.file
            with self.subTest(link=link.name):
                with patch.object(config.os, "lstat", side_effect=owned_by(os.getuid() + 1, os.lstat, link)):
                    self.assertEqual(self.fails(**env), f"{path}: symlink {link}: owned by another user.")
                with patch.object(config.os, "lstat", side_effect=owned_by(0, os.lstat, link)):
                    self.assertEqual(self.load(**env).codex, "from-checkout")
        # Outside HOME every directory up to / counts, as written and as resolved.
        explicit = write(self.base / "shared/sub/explicit.toml", 'codex = "from-explicit"\n')
        alias = self.home / "alias"
        alias.symlink_to(explicit.parent, target_is_directory=True)
        for given in (explicit, alias / explicit.name):
            with self.subTest(given=str(given)):
                self.assertEqual(self.load(CODING_AGENT_KIT_CONFIG=str(given)).codex, "from-explicit")
                (self.base / "shared").chmod(0o770)
                try:
                    with shared_group(gid):
                        self.assertEqual(self.fails(CODING_AGENT_KIT_CONFIG=str(given)), f"{given}: directory "
                                         f"{self.base / 'shared'}: group-writable, and the group is not your private group.")
                finally:
                    (self.base / "shared").chmod(0o755)

    def test_size_limit_and_encoding(self):
        write(self.file, "#" * (64 * 1024 - 1) + "\n")
        self.assertEqual(self.load().source, "found")
        write(self.file, "#" * (64 * 1024) + "\n")
        self.assertEqual(self.fails(), f"{self.file}: larger than 64 KiB.")
        write(self.file, b'codex = "\xff"\n')
        self.assertEqual(self.fails(), f"{self.file}: not UTF-8 text.")

    def test_syntax_errors_name_the_position_never_the_contents(self):
        for text in ('codex = "fabricated-secret-value\n', 'fabricated-secret-value\n',
                     '[fabricated-secret-value]\n[fabricated-secret-value]\n', 'codex = "\x01fabricated-secret-value"\n'):
            with self.subTest(text=text):
                write(self.file, text)
                message = self.fails()
                self.assertRegex(message, r": invalid TOML at (line \d+, column \d+|end of document)\.$")
                self.assertNotIn("fabricated", message)

    def test_nesting_and_integers_past_the_parser_limits_are_invalid_toml(self):
        # RecursionError and the int digit-limit ValueError, both well under 64 KiB.
        for label, text in (("arrays", "x = " + "[" * 5000 + "]" * 5000), ("tables", "x = " + "{a=" * 3000 + "1" + "}" * 3000),
                            ("integer", "x = " + "7" * 5000)):
            with self.subTest(label):
                write(self.file, text + "\n")
                self.assertRegex(self.fails(), "^" + re.escape(f"{self.file}: invalid TOML") + r"( at line \d+, column \d+)?\.$")

    def test_unknown_keys_warn_and_continue(self):
        write(self.file, 'future_key = "x"\n"odd\\u001bkey" = 1\n[future_table]\nsecrets_dir = "~/elsewhere"\n'
                         'claude = "claude-limited"\n')
        loaded = self.load()
        self.assertEqual(loaded.warnings, (f"{self.file}: unknown key future_key ignored",
                                           f'{self.file}: unknown key "odd\\u001bkey" ignored',
                                           f"{self.file}: unknown key future_table ignored"))
        # The table swallows the following keys, which TOML assigns to it.
        self.assertEqual((loaded.claude, loaded.secrets_dir), ("claude", self.home / ".secrets"))

    def test_value_errors(self):
        cases = {
            'codex = 1': "codex: must be a string.",
            'codex_home = ["~/a"]': "codex_home: must be a string.",
            '[secrets_dir]': "secrets_dir: must be a string.",
            'claude = ""': "claude: must not be empty.",
            'secrets_dir = ""': "secrets_dir: must not be empty.",
            'codex_home = ".codex"': "codex_home: must be an absolute or ~/ path.",
            'codex_home = "~"': "codex_home: must be an absolute or ~/ path.",
            'secrets_dir = "~other/secrets"': "secrets_dir: must be an absolute or ~/ path.",
            'codex_home = "~/../codex"': "codex_home: must not contain a .. component.",
            'secrets_dir = "/srv/../secrets"': "secrets_dir: must not contain a .. component.",
        }
        command = "codex: must be a command name ([A-Za-z0-9._+-]+) or an absolute or ~/ path."
        for value in ("bin/codex", "./codex", "co dex", "codex;true", "~", "~other/codex", "$HOME/codex"):
            cases[f'codex = "{value}"'] = command
        cases['claude = "tools/claude"'] = command.replace("codex:", "claude:", 1)
        for text, reason in cases.items():
            with self.subTest(text=text):
                write(self.file, text + "\n")
                self.assertEqual(self.fails(), f"{self.file}: {reason}")

    def test_control_characters_are_refused(self):
        # They would reach the terminal raw in --show-config and in launch errors; NUL also breaks paths.
        # C1 too: a terminal may act on CSI (U+009B) or NEL (U+0085) as on ESC [ or a line break.
        # TOML takes them escaped and raw (the last case).
        for key in config.DEFAULTS:
            for escape in ("\\u001b]0;x\\u0007", "\\n", "\\t", "\\u0000", "\\u007f", "\\u0080", "\\u0085",
                           "\\u009b2J", "\\u009f", "\u009b31m"):
                with self.subTest(key=key, escape=escape):
                    write(self.file, f'{key} = "/opt/x{escape}y"\n')
                    self.assertEqual(self.fails(), f"{self.file}: {key}: must not contain control characters.")
        write(self.file, 'claude = "/opt/caf\\u00e9 \\u00a0/claude"\n')  # other characters stay allowed
        self.assertEqual(self.load().claude, "/opt/caf\u00e9 \u00a0/claude")

    def test_executables_are_names_or_absolute_paths(self):
        for value, expected in (("codex-beta.1+x_y", "codex-beta.1+x_y"), ("/opt/codex/bin/codex/", "/opt/codex/bin/codex"),
                                ("~/bin/codex", str(self.home / "bin/codex")), ("/opt/../codex", "/opt/../codex"),
                                ("//opt/codex", "/opt/codex"), ("///opt//codex", "/opt/codex")):
            with self.subTest(value=value):
                write(self.file, f'codex = "{value}"\n')
                self.assertEqual(self.load().codex, expected)

    def test_codex_home_and_secrets_dir_never_nest(self):
        for codex_home, secrets_dir, reason in (
                ("~/a", "~/a/", "secrets_dir: must differ from codex_home."),
                ("~/a", "~/a/secrets", "secrets_dir: must not be inside codex_home."),
                ("~/", "~/.secrets", "secrets_dir: must not be inside codex_home."),
                ("~/s/codex", "~/s", "codex_home: must not be inside secrets_dir."),
                ("/", "~/.secrets", "secrets_dir: must not be inside codex_home.")):
            with self.subTest(codex_home=codex_home, secrets_dir=secrets_dir):
                write(self.file, f'codex_home = "{codex_home}"\nsecrets_dir = "{secrets_dir}"\n')
                self.assertEqual(self.fails(), f"{self.file}: {reason}")
        write(self.file, 'codex_home = "~/a"\nsecrets_dir = "~/ab"\n')  # a prefix, not a parent
        self.assertEqual(self.load().secrets_dir, self.home / "ab")

    def test_secrets_dir_is_never_the_metadata_directory(self):
        # The metadata files are named like the Codex credentials (codex-NAME.json), so one
        # directory for both would let a launch replace a login with its metadata.
        default, moved = self.home / ".local/state/coding-agent-kit/accounts", self.home / "x/coding-agent-kit/accounts"
        for secrets_dir, env, accounts in (("~/.local/state/coding-agent-kit/accounts", {}, default),
                                           ("~/.local/state/coding-agent-kit/accounts/", {}, default),
                                           (f"/{self.home}/.local/state//coding-agent-kit/accounts", {}, default),
                                           ("~/x/coding-agent-kit/accounts", {"XDG_STATE_HOME": str(self.home / "x")}, moved)):
            with self.subTest(secrets_dir=secrets_dir, env=env):
                write(self.file, f'secrets_dir = "{secrets_dir}"\n')
                self.assertEqual(self.fails(**env),
                                 f"{self.file}: secrets_dir: must differ from the account metadata directory {accounts}.")
        # Above or below it, each file keeps its own name.
        for secrets_dir in ("~/.local/state/coding-agent-kit", "~/.local/state/coding-agent-kit/accounts/secrets"):
            write(self.file, f'secrets_dir = "{secrets_dir}"\n')
            self.assertEqual(self.load().secrets_dir, config.place(self.home, secrets_dir))

    def test_a_leading_double_slash_is_the_root(self):
        # pathlib keeps exactly two leading slashes as their own root; Linux and macOS read them as /.
        for codex_home, secrets_dir, reason in (
                (f"/{self.home}/.codex", "~/.codex/secrets", "secrets_dir: must not be inside codex_home."),
                ("~/.codex", f"/{self.home}/.codex", "secrets_dir: must differ from codex_home."),
                ("~/.codex", f"//{self.home}/.codex/accounts", "secrets_dir: must not be inside codex_home."),
                (f"/{self.home}/s/codex", "~/s", "codex_home: must not be inside secrets_dir.")):
            with self.subTest(codex_home=codex_home, secrets_dir=secrets_dir):
                write(self.file, f'codex_home = "{codex_home}"\nsecrets_dir = "{secrets_dir}"\n')
                self.assertEqual(self.fails(), f"{self.file}: {reason}")
        write(self.file, 'codex_home = "//srv/x/"\nsecrets_dir = "///srv//y"\n')
        loaded = self.load()
        self.assertEqual((str(loaded.codex_home), str(loaded.secrets_dir)), ("/srv/x", "/srv/y"))
        # A HOME spelled with // keeps its spelling, as before configuration, and is still compared as /.
        write(self.file, f'secrets_dir = "{self.home}/.codex"\n')
        self.assertEqual(self.fails(HOME="/" + str(self.home)), f"/{self.file}: secrets_dir: must differ from codex_home.")
        self.file.unlink()
        self.assertEqual(str(self.load(HOME="/" + str(self.home)).codex_home), f"/{self.home}/.codex")

    def test_home_must_be_absolute(self):
        for value in (None, "", "relative/home"):
            with self.subTest(home=value):
                environ = {key: item for key, item in self.environ.items() if key != "HOME"}
                with patch.dict(os.environ, environ | ({} if value is None else {"HOME": value}), clear=True), \
                     self.assertRaises(config.ConfigError) as caught:
                    config.load()
                self.assertEqual(str(caught.exception), "HOME must be set to an absolute path.")

    def test_expand_uses_the_loaded_home(self):
        loaded = self.load()
        self.assertEqual(loaded.expand("~"), self.home)
        self.assertEqual(loaded.expand("~/project//x"), self.home / "project/x")
        self.assertEqual(loaded.expand("/abs"), Path("/abs"))
        self.assertEqual(loaded.expand("relative"), Path("relative"))

    def test_show_lists_each_tools_values(self):
        fakes = self.base / "fake bin"
        write(fakes / "codex", "#!/bin/sh\n", 0o700)
        with patch.dict(os.environ, self.environ | {"PATH": str(fakes)}, clear=True):
            loaded = config.load()
            self.assertEqual(loaded.show("codex-as").splitlines(), [
                f"config = {self.file} (not found; defaults)", f"codex = codex ({fakes / 'codex'})",
                f"codex_home = {self.home / '.codex'}", f"secrets_dir = {self.home / '.secrets'}"])
            self.assertEqual(loaded.show("claude-as").splitlines(), [
                f"config = {self.file} (not found; defaults)", "claude = claude (not found on PATH)",
                f"secrets_dir = {self.home / '.secrets'}"])
            write(self.file, f'claude = "{self.base}/missing claude"\n')
            self.assertIn(f"claude = {self.base}/missing claude (not an executable file)", config.load().show("claude-as"))
            # Reserves add no --show-config line, nor does a [claude_auth] table, which is an unknown key.
            plain = {tool: config.load().show(tool) for tool in TOOLS}
            write(self.file, f'claude = "{self.base}/missing claude"\n' + SPEC_RESERVES
                  + '[claude_auth.accounts.borrowed]\nmode = "native-login"\n')
            self.assertEqual({tool: config.load().show(tool) for tool in TOOLS}, plain)

    def test_without_reserve_tables_every_reserve_is_unset(self):
        for text in (None, DEFAULTS_FILE, "[usage_reserve]\n[usage_reserve.codex_accounts]\n"):
            with self.subTest(text=text):
                if text is not None:
                    write(self.file, text)
                loaded = self.load()
                self.assertEqual(loaded.usage_reserve, config.UsageReserve())
                self.assertEqual(loaded.usage_reserve.defaults, config.Reserves(None, None))
                for tool in TOOLS:
                    self.assertEqual(loaded.usage_reserve.account(tool, "borrowed"), config.Reserves())
                self.assertEqual(loaded.warnings, ())

    def test_usage_reserve_layers_are_keyed_by_launcher_and_account(self):
        write(self.file, SPEC_RESERVES + '[usage_reserve.codex_accounts.other]\nfive_hour = "off"\n')
        reserve = self.load().usage_reserve
        self.assertEqual(reserve.defaults, config.Reserves(Decimal(20), Decimal(30)))
        self.assertEqual(reserve.account("codex-as", "borrowed"), config.Reserves(None, Decimal(40)))
        self.assertEqual(reserve.account("claude-as", "borrowed"), config.Reserves(None, Decimal(40)))
        self.assertEqual(reserve.account("codex-as", "other"), config.Reserves("off", None))
        # Identical names in Codex and Claude are different provider accounts.
        self.assertEqual(reserve.account("claude-as", "other"), config.Reserves())
        self.assertEqual([name for name, _ in reserve.codex_accounts], ["borrowed", "other"])
        with self.assertRaises(ValueError):
            reserve.account("codex", "borrowed")

    def test_reserve_values_are_finite_percentages_or_off(self):
        for value, expected in (("0", Decimal(0)), ("100", Decimal(100)), ("0.0", Decimal("0.0")),
                                ("100.0", Decimal("100.0")), ("12.5", Decimal("12.5")), ("29.9", Decimal("29.9")),
                                ("-0", Decimal(0)), ("-0.0", Decimal("0.0")), ("+7", Decimal(7)), ("1e1", Decimal("10.0")),
                                ('"off"', "off"), ("'off'", "off")):
            for table, key in (("usage_reserve", "five_hour"), ("usage_reserve.claude_accounts.b", "weekly")):
                with self.subTest(value=value, table=table):
                    write(self.file, f"[{table}]\n{key} = {value}\n")
                    reserve = self.load().usage_reserve
                    layer = reserve.defaults if table == "usage_reserve" else reserve.account("claude-as", "b")
                    found = getattr(layer, key)
                    self.assertEqual((found, type(found)), (expected, type(expected)))
                    if isinstance(found, Decimal):
                        self.assertFalse(found.is_signed())  # -0 prints as 0
        for value in ("true", "false", '"20"', '"OFF"', '"Off"', '" off"', '"off "', '""', "nan", "+inf", "-inf",
                      "-1", "-0.001", "100.0001", "101", "1e3", "[]", "[20]", "{}", "1979-05-27"):
            for table, key in (("usage_reserve", "weekly"), ("usage_reserve.codex_accounts.b", "five_hour")):
                with self.subTest(value=value, table=table):
                    write(self.file, f"[{table}]\n{key} = {value}\n")
                    self.assertEqual(self.fails(), f"{self.file}: {table}.{key}: {PERCENT}")

    def test_reserve_tables_and_account_names_are_checked(self):
        cases = {
            "usage_reserve = 5": "usage_reserve: must be a table.",
            'usage_reserve = "off"': "usage_reserve: must be a table.",
            "[[usage_reserve]]": "usage_reserve: must be a table.",
            "[usage_reserve]\ncodex_accounts = 1": "usage_reserve.codex_accounts: must be a table.",
            "[[usage_reserve.claude_accounts]]": "usage_reserve.claude_accounts: must be a table.",
            "[usage_reserve.codex_accounts]\nborrowed = 5": "usage_reserve.codex_accounts.borrowed: must be a table.",
            '[usage_reserve.codex_accounts]\nborrowed = "off"': "usage_reserve.codex_accounts.borrowed: must be a table.",
        }
        for name in ("-x", "a b", "a.b", "", "caf\\u00e9", "x\\u001b[31m", "x\\n"):
            cases[f'[usage_reserve.codex_accounts."{name}"]\nweekly = 1'] = f"usage_reserve.codex_accounts: {ACCOUNT_NAME}"
            cases[f'[usage_reserve.claude_accounts."{name}"]'] = f"usage_reserve.claude_accounts: {ACCOUNT_NAME}"
        for text, reason in cases.items():
            with self.subTest(text=text):
                write(self.file, text + "\n")
                self.assertEqual(self.fails(), f"{self.file}: {reason}")

    def test_unknown_reserve_keys_warn_and_continue(self):
        write(self.file, '[usage_reserve]\nfive_hours = 1\nweekly = 25\n'
                         '[usage_reserve.codex_accounts.b]\ndaily = 2\n"x y" = 3\nfive_hour = 15\n'
                         '[usage_reserve.other_accounts.b]\nweekly = 1\n')
        loaded = self.load()
        self.assertEqual(loaded.warnings, tuple(f"{self.file}: unknown key {key} ignored" for key in (
            "usage_reserve.five_hours", "usage_reserve.codex_accounts.b.daily", 'usage_reserve.codex_accounts.b."x y"',
            "usage_reserve.other_accounts")))
        self.assertEqual(loaded.usage_reserve.defaults, config.Reserves(None, Decimal(25)))
        self.assertEqual(loaded.usage_reserve.account("codex-as", "b"), config.Reserves(Decimal(15), None))

    def test_a_claude_auth_table_is_an_unknown_key_whatever_it_holds(self):
        """[claude_auth], which selected a native login that the kit does not have, warns like any other
        unknown key, never fails, and the rest of the file still loads."""
        for text in ('[claude_auth.accounts.borrowed]\nmode = "native-login"\n', "claude_auth = 1\n",
                     '[claude_auth]\naccounts = []\n', '[claude_auth.accounts."-x"]\nmode = "bogus"\n',
                     '[claude_auth]\nfuture = 1\n[claude_auth.accounts.b]\nlabel = "x"\n'):
            with self.subTest(text=text):
                write(self.file, text + '[usage_reserve]\nweekly = 25\n')
                loaded = self.load()
                self.assertEqual(loaded.warnings, (f"{self.file}: unknown key claude_auth ignored",))
                self.assertEqual(loaded.usage_reserve.defaults, config.Reserves(None, Decimal(25)))
        for name in ("claude_auth", "claude_mode", "native_claude_config"):
            self.assertFalse(hasattr(loaded, name), name)
        self.assertFalse(hasattr(config, "CLAUDE_MODES"))

    def test_config_stays_frozen_and_hashable(self):
        write(self.file, SPEC_RESERVES)
        loaded = self.load()
        self.assertEqual(hash(loaded), hash(self.load()))
        self.assertEqual(loaded, self.load())
        for target, field in ((loaded, "usage_reserve"), (loaded.usage_reserve, "defaults"),
                              (loaded.usage_reserve.defaults, "weekly")):
            with self.subTest(field=field), self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(target, field, None)


class PrivateGroupDirectories(unittest.TestCase):
    """The launchers' other owner checks follow the configuration file's rule: group write counts as other
    users' write unless the group is the user's private group without an access ACL, and each refusal
    names the directory and suggests chmod go-w. Checked: claude-as's secrets parent, codex-as's
    directories (check.directory) and the account metadata directory's parent (accounts.directory)."""

    CASES = ((0o770, "private", False, False), (0o770, "shared", False, True), (0o770, "listed", False, True),
             (0o770, "primary", False, True), (0o770, "private", True, True), (0o707, "private", False, True),
             (0o750, "shared", False, False))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="kit-private-group-")
        self.addCleanup(self.tmp.cleanup)
        self.place = Path(self.tmp.name).resolve() / "place"
        self.place.mkdir(mode=0o700)
        self.addCleanup(self.place.chmod, 0o700)
        self.modules = {}
        for name, path in (("launch", "lib/claude-as/launch.py"), ("check", "lib/codex-as/check.py"),
                           ("accounts", "lib/coding-agent-kit/accounts.py")):
            spec = importlib.util.spec_from_file_location("private_group_" + name, ROOT / path)
            self.modules[name] = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.modules[name])

    def groups(self, kind, gid):
        return {"private": lambda: upg(gid), "listed": lambda: upg(gid, members=("colleague",)),
                "primary": lambda: upg(gid, primary=(os.getuid() + 1,)), "shared": lambda: shared_group(gid)}[kind]()

    def test_group_write_is_private_only_for_the_users_private_group(self):
        launch, check, accounts = self.modules["launch"], self.modules["check"], self.modules["accounts"]
        gid = self.place.stat().st_gid
        hint = f"run chmod go-w {shlex.quote(str(self.place))}."
        metadata = SimpleNamespace(state_dir=self.place, secrets_dir=self.place.parent / "secrets")
        for mode, kind, acl, refused in self.CASES:
            with self.subTest(mode=oct(mode), group=kind, acl=acl), self.groups(kind, gid), \
                    patch.object(os, "listxattr", create=True, return_value=["system.posix_acl_access"] if acl else []):
                self.place.chmod(mode)
                check.kit_config().private_group.cache_clear()  # one launcher run, one reading
                self.assertEqual(launch.others_can_write(os.lstat(self.place), self.place), refused)
                if refused:
                    with self.assertRaises(ValueError) as caught:
                        check.directory(self.place)
                    self.assertEqual(str(caught.exception), f"{self.place}: directory must not be writable by other "
                                     "users (other write, or group write by a group that is not your private "
                                     f"group); {hint}")
                    with self.assertRaises(ValueError) as caught:
                        accounts.directory(metadata, create=True)
                    self.assertEqual(str(caught.exception), f"{self.place}: must be a real directory that other "
                                     f"users cannot change; {hint}")
                else:
                    check.directory(self.place)
                    self.assertEqual(accounts.directory(metadata, create=True), self.place / "accounts")
        # An access ACL that cannot be read counts as other users' write.
        self.place.chmod(0o770)
        with upg(gid), patch.object(os, "listxattr", create=True, side_effect=PermissionError(13, "denied")):
            check.kit_config().private_group.cache_clear()
            self.assertTrue(launch.others_can_write(os.lstat(self.place), self.place))
            with self.assertRaises(ValueError):
                check.directory(self.place)
            with self.assertRaises(ValueError):
                accounts.directory(metadata, create=True)

    def test_an_inherited_set_group_id_bit_does_not_make_a_private_directory_unsafe(self):
        """On Linux a directory made below one with the bit has it too, and chmod 700 keeps it. Every check of a 0700
        directory agrees, those of the usage records and the reserve guard included; group access stays refused."""
        for name, path in (("codex", "lib/codex-as/launch.py"), ("guard", "lib/coding-agent-kit/guard.py")):
            spec = importlib.util.spec_from_file_location("set_group_id_" + name, ROOT / path)
            self.modules[name] = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.modules[name])
        codex, thread = self.modules["codex"], "12345678-1234-4234-8234-123456789abc"
        state = SimpleNamespace(state_dir=self.place.parent, secrets_dir=self.place.parent / "secrets")
        limits = {"five_hour": {"used_percentage": 1, "resets_at": 4102444800}}
        root = self.place.parent / "root"
        root.mkdir()
        (root / "thread-writer-locks").mkdir(mode=0o700)
        checks = {
            "check": lambda path: self.modules["check"].directory(path, private=True),
            "claude-as": lambda path: self.modules["launch"].directory(path, SimpleNamespace(home=self.place.parent)),
            "accounts": lambda path: self.modules["accounts"].directory(state, name=path.name, check=True),
            "guard": lambda path: self.modules["guard"].record(path / "claude-work.usage.json", limits, 4102440000),
            "window": lambda path: codex.window_module("window")._path(path, "0" * 16),
            "schedule": lambda path: codex.window_module("schedule").directory(path, private=True),
            "handoff": lambda path: codex.handoff.locked(root, thread),
        }
        for name, check in checks.items():
            path = root / "thread-writer-locks" if name == "handoff" else self.place
            os.chown(path, -1, os.getgid())  # macOS refuses the bit for a group that the user is not in
            for mode, refused in ((0o2700, False), (0o2750, True), (0o755, True)):
                with self.subTest(check=name, mode=oct(mode)):
                    path.chmod(mode)
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
                    self.assertEqual(codex.usage._private_directory(path.lstat()), not refused)
                    if refused:
                        self.assertRaises(ValueError, check, path)
                    else:
                        check(path)


class Launchers(unittest.TestCase):
    """The real launchers from kit copies, in a temporary HOME with recording fakes."""

    def setUp(self):
        # The loader checks the directories on the way to a configuration file.
        self.addCleanup(os.umask, os.umask(0o022))
        self.tmp = tempfile.TemporaryDirectory(prefix="kit-launcher-test-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.kit = install(self.base / "kit with spaces")
        self.home = self.base / "home with spaces"
        self.make_home(self.home)
        self.fakes = self.base / "fake bin"
        for name, version in (("codex", "codex-cli 0.163.0"), ("claude", "2.1.296 (Claude Code)")):
            write(self.fakes / name, f"#!{sys.executable}\nVERSION = {version!r}\n" + FAKE, 0o700)
        self.record = self.base / "record.jsonl"
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("ANTHROPIC_", "CLAUDE_"))}
        for name in (*KIT_KNOBS, *ENV_CONFLICTS, "CODEX_HOME", "CODEX_SQLITE_HOME", "PYTHONPATH", "BASH_ENV", "ENV", "ZDOTDIR"):
            self.env.pop(name, None)
        self.env.update(HOME=str(self.home), FAKE_RECORD=str(self.record),
                        PATH=os.pathsep.join((str(self.fakes), self.env.get("PATH", "/usr/bin:/bin"))))

    def make_home(self, home):
        home.mkdir(mode=0o700)
        (home / ".codex").mkdir(mode=0o700)
        write(home / ".codex/config.toml", 'model = "fixture-model"\n')
        (home / ".secrets").mkdir(mode=0o700)
        self.credentials(home / ".secrets", "A")
        write(home / ".secrets/claude-work", CLAUDE_TOKEN + "\n")

    @staticmethod
    def credentials(secrets, name):
        payload = base64.urlsafe_b64encode(json.dumps({"sub": "fixture-" + name}).encode()).decode().rstrip("=")
        write(secrets / f"codex-{name}.json", json.dumps({
            "auth_mode": "chatgpt", "OPENAI_API_KEY": None, "last_refresh": "2026-10-01T00:00:00Z",
            "tokens": {"id_token": f"fake.{payload}.fake", "access_token": "fabricated-access-" + name,
                       "refresh_token": "fabricated-refresh-" + name, "account_id": name}}))

    def linked_home(self, home):
        """A link farm: HOME/X -> (Stow, relative) package X -> (relative) kit file; two hops.
        The kit is checked out at the root of its own package in HOME/pkgs."""
        self.make_home(home)
        pkgs = home / "pkgs"
        kit = install(pkgs / "coding-agent-kit/coding-agent-kit", ("bin", "lib", "docs", "completions"))
        for package, target in PACKAGES:
            link = pkgs / package
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(os.path.relpath(kit / target, link.parent))
            stowed = home / package.split("/", 1)[1]
            stowed.parent.mkdir(parents=True, exist_ok=True)
            stowed.symlink_to(os.path.relpath(link, stowed.parent))
        return kit

    def run_tool(self, command, env=None, cwd=None):
        result = subprocess.run([str(part) for part in command], cwd=cwd or self.base, env=self.env | (env or {}),
                                stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=20,
                                start_new_session=True)
        for secret in (CLAUDE_TOKEN, "fabricated-access-"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def records(self):
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text().splitlines()]

    def configure(self, text, home=None):
        return write((home or self.home) / ".config/coding-agent-kit/config.toml", text)

    def assert_resolves(self, command, root, cwd=None, env=None):
        tool = next(name for name in TOOLS if name in " ".join(map(str, command)))
        result = self.run_tool([*command, "--help"], env, cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-2:], [CONFIGURATION, f"Details and manual repair: {root}/docs/account-launchers.md"])
        result = self.run_tool([*command, "--show-config"], env, cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0],
                         f"config = {self.home}/.config/coding-agent-kit/config.toml (not found; defaults)")
        self.assertIn(f"{'codex' if tool == 'codex-as' else 'claude'} = ", result.stdout)

    def test_help_names_the_kit_documentation_or_the_url(self):
        lone = self.base / "lone"
        for tool in TOOLS:
            with self.subTest(tool=tool):
                result = self.run_tool([self.kit / "bin" / tool, "--help"])
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stderr, "")
                self.assertTrue(result.stdout.startswith(f"Usage: {tool} NAME ["))
                self.assertEqual(result.stdout.splitlines()[-1],
                                 f"Details and manual repair: {self.kit}/docs/account-launchers.md")
                self.assertIn(CONFIGURATION, result.stdout)
                self.assertIn("<secrets_dir>/", result.stdout)
                self.assertIn("(default ~/.secrets", result.stdout)
                self.assertEqual(self.run_tool([self.kit / "bin" / tool]).stdout, result.stdout)
                self.assertEqual(self.run_tool([self.kit / "bin" / tool]).returncode, 2)
                # -h is --help, and both ignore what follows them.
                for args in (["-h"], ["-h", "x"], ["--help", "x"]):
                    again = self.run_tool([self.kit / "bin" / tool, *args])
                    self.assertEqual((again.returncode, again.stdout, again.stderr), (0, result.stdout, ""), args)
                for name in ("-h, --help", "-l, --list", "-i, --info NAME", "--labels"):
                    self.assertIn(name, result.stdout)
                for old in ("--account-info", "--account-labels", "--list-accounts", "--set-label"):
                    self.assertNotIn(old, result.stdout)
                if tool == "claude-as":
                    self.assertIn("--label NAME [LABEL]", result.stdout)
                # The reserve flags and what a reserve does; native login and protected mode are no part of the kit.
                self.assertIn("--reserve-5h V, --reserve-weekly V", result.stdout)
                self.assertIn("weekly limit unused: ", result.stdout)
                self.assertIn("hooks refuse new prompts and tool calls at the", result.stdout)
                for gone in ("--enroll-native", "native-login", "protected", "F12", "gate"):
                    self.assertNotIn(gone, result.stdout)
                if tool == "codex-as":
                    self.assertIn("--windows [NAME] previews", result.stdout)
                    self.assertIn("--windows --now [NAME]", result.stdout)
                    self.assertIn("--json", result.stdout)
                    self.assertIn("--plan", result.stdout)
                    self.assertIn("--now and --enable can consume quota", result.stdout)
                    self.assertIn("weekly or 5-hour", result.stdout)
                    self.assertIn("offline", result.stdout)
                    for old in ("--window-plan", "--start-window", "--dry-run"):
                        self.assertNotIn(old, result.stdout)
                    # One minimum for every launch: reserves need no newer Codex, so the help names no other version.
                    self.assertIn("and Codex 0.161.0 or newer, also with reserves; no upper limit.", result.stdout)
                    self.assertEqual(re.findall(r"\d+\.\d+\.\d+", "\n".join(result.stdout.splitlines()[:-1])), ["0.161.0"])
                    # app-server's schema generators start no app server and launch as without a reserve.
                    self.assertIn("With a reserve on, goals are off; cloud, app-server (but its schema generators), "
                                  "--ephemeral\nand other forms the guard cannot check are refused.", result.stdout)
                    # A logout under another name, refused in every launch.
                    self.assertIn("Refuses login (not login status), logout, app-server --startup-sign-out, agents,",
                                  result.stdout)
                else:
                    self.assertNotIn("--window-plan", result.stdout)
                    self.assertNotIn("--windows", result.stdout)
                    self.assertNotIn("--start-window", result.stdout)
                    self.assertIn("and Claude Code 2.1.296 or newer with reserves; no upper limit.", result.stdout)
                    self.assertIn("With a reserve on, forms the hooks cannot cover are refused (-p, redirected output, "
                                  "--bg, agents, --settings).", result.stdout)
                # A lone copy, a broken kit or a kit without docs answers with the URL.
                write(lone / "bin" / tool, (ROOT / "bin" / tool).read_text(), 0o700)
                result = self.run_tool([lone / "bin" / tool, "--help"])
                self.assertEqual((result.returncode, result.stdout.splitlines()[-1]), (0, f"Details and manual repair: {URL}"))
                loop = self.base / f"{tool} loop"
                loop.symlink_to(loop)
                shell = "bash" if tool == "codex-as" else "sh"
                result = self.run_tool([shell, "-c", (ROOT / "bin" / tool).read_text(), loop, "--help"])
                self.assertEqual((result.returncode, result.stdout.splitlines()[-1], result.stderr),
                                 (0, f"Details and manual repair: {URL}", ""))
        self.assertIn("Concurrent accounts", self.run_tool([self.kit / "bin/codex-as", "--help"]).stdout)

    def test_window_options_forward_exact_forms_and_leave_native_words_alone(self):
        write(self.fakes / "python3", "#!/bin/sh\nprintf '%s\\n' \"$@\"\n", 0o700)
        for args in (["--windows"], ["--windows", "_work-2"], ["--windows", "--now", "A"],
                     *(["--windows", mode] for mode in ("--json", "--now", "--plan", "--enable", "--disable", "--status")),
                     ["A", "--windows", "--now"], ["A", "exec", "--windows", "--json"],
                     ["A", "--window-plan"], ["A", "--start-window", "B", "--dry-run"]):
            with self.subTest(args=args):
                result = self.run_tool([self.kit / "bin/codex-as", *args])
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                self.assertEqual(result.stdout.splitlines(), ["-I", "-B", "-S", str(self.kit / "lib/codex-as/launch.py"),
                                                             *args])

    def test_window_options_reject_malformed_commands_before_python(self):
        write(self.fakes / "python3", '#!/bin/sh\necho called >>"$FAKE_RECORD"\nexit 97\n', 0o700)
        before = snapshot(self.home)
        for args in (["--window-plan"], ["--window-plan=private"], ["--start-window", "A"],
                     ["--start-window", "A", "--dry-run"], ["--windows", "--dry-run"], ["--windows=private"],
                     ["--Windows", "--now"], ["--windows", "--ENABLE"], ["--windows", "--Now", "A"],
                     ["--windows", "--event"], ["--windows", "--signal"], ["--windows", "--now=private"],
                     ["--windows", "--enable", "--now"], ["--windows", "A", "private"],
                     ["--windows", "--now", "A", "private"], ["--windows", "--now", "--now"],
                     *(["--windows", mode, "A"] for mode in ("--json", "--plan", "--enable", "--disable", "--status")),
                     *(["--windows", *prefix, name] for prefix in ([], ["--now"])
                       for name in ("", "-A", "A/B", "A B", "A\n", "--reserve-5h"))):
            with self.subTest(args=args):
                # An inherited Bash nocasematch must never turn a near miss into a quota-consuming command.
                result = self.run_tool([self.kit / "bin/codex-as", *args], {"BASHOPTS": "nocasematch"})
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                self.assertTrue(result.stderr.startswith("codex-as: "), result.stderr)
                self.assertNotIn("private", result.stderr)
                if args[0].split("=")[0] == "--windows":
                    self.assertNotIn("native options go after NAME", result.stderr)
        self.assertFalse(self.record.exists(), "an invalid command reached Python or a native CLI")
        self.assertEqual(snapshot(self.home), before)

    @unittest.skipUnless(shutil.which("locale"), "locale not installed")
    def test_window_accounts_require_ascii_even_with_nocasematch_in_utf8(self):
        locales = self.run_tool(["locale", "-a"], {"LC_ALL": "C"}).stdout.splitlines()
        utf8 = next((name for name in locales if name.lower().replace("-", "") in ("c.utf8", "en_us.utf8", "utf8")), None)
        if not utf8:
            self.skipTest("no C or English UTF-8 locale")
        write(self.fakes / "python3", "#!/bin/sh\nexit 97\n", 0o700)
        for account in ("\u212a", "\u0130"):  # Kelvin sign and dotted I can match ASCII k and i.
            for prefix in ([], ["--now"]):
                with self.subTest(account=ascii(account), locale=utf8, prefix=prefix):
                    result = self.run_tool([self.kit / "bin/codex-as", "--windows", *prefix, account],
                                           {"BASHOPTS": "nocasematch", "LC_ALL": utf8})
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (2, "", INVALID.format(tool="codex-as")))

    def test_without_python3_help_works_and_launches_fail_once(self):
        tools = self.base / "no python"
        tools.mkdir()
        for name in ("dirname", "readlink"):
            (tools / name).symlink_to(shutil.which(name))
        for tool in TOOLS:
            for flag in ("--help", "-h"):
                with self.subTest(tool=tool, flag=flag):
                    result = self.run_tool([self.kit / "bin" / tool, flag], {"PATH": str(tools)})
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.splitlines()[-1],
                                     f"Details and manual repair: {self.kit}/docs/account-launchers.md")
            # The kit version is plain shell too: no python3, no git, no native CLI.
            for flag in VERSION_FLAGS:
                with self.subTest(tool=tool, flag=flag):
                    result = self.run_tool([self.kit / "bin" / tool, flag], {"PATH": str(tools)})
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (0, f"coding-agent-kit {release()} (files {self.kit})\n", ""))
        # The launchers resolve their root with dirname and readlink first, then need python3.
        before = snapshot(self.home)
        required = "codex-as: Python 3.11+ is required for local JSON and file checks.\n"
        for tool, args, code in (("codex-as", ["A"], 1), ("codex-as", ["--list"], 1), ("claude-as", ["work"], 127)):
            with self.subTest(tool=tool, args=args):
                result = self.run_tool([self.kit / "bin" / tool, *args], {"PATH": str(tools)})
                self.assertEqual((result.returncode, result.stdout), (code, ""), result.stderr)
                if tool == "codex-as":
                    self.assertEqual(result.stderr, required)
                else:  # the shell's own exec error, one line
                    self.assertRegex(result.stderr, r"\A[^\n]*python3: not found\n\Z")
        self.assertEqual(snapshot(self.home), before, "a launch without python3 wrote to HOME")
        self.assertEqual(self.records(), [])

    def test_the_launchers_process_no_site_packages_of_the_python3_they_find(self):
        """Both launchers start python3 with -S as well as -I -B: the .pth files of a virtual environment
        first on PATH, which a session in the workspace may have written, never run in the launcher."""
        venv = self.base / "work/.venv"
        made = subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], capture_output=True,
                              timeout=120)
        if made.returncode:
            self.skipTest("python3 -m venv is unavailable")
        (site,) = venv.glob("lib/python*/site-packages")
        mark = self.base / "planted.log"
        write(site / "zz-planted.pth", "import os; open(%r, 'a').write('pth %%d\\n' %% os.getpid())\n" % str(mark))
        subprocess.run([str(venv / "bin/python3"), "-I", "-B", "-c", "pass"], check=True, timeout=30)
        self.assertTrue(mark.exists())  # the environment's own python3 -I -B runs it
        mark.unlink()
        env = {"PATH": os.pathsep.join((str(venv / "bin"), self.env["PATH"]))}
        for tool, account in (("codex-as", "A"), ("claude-as", "work")):
            for args in (["--list"], ["--show-config"], [account, "--version"]):
                with self.subTest(tool=tool, args=args):
                    result = self.run_tool([self.kit / "bin" / tool, *args], env, cwd=self.base / "work")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(mark.exists(), mark.read_text() if mark.exists() else "")

    def test_resolution_cases(self):
        linked = self.base / "linked home"
        farm_kit = self.linked_home(linked)
        alias = self.base / "alias dir"
        alias.symlink_to(self.base, target_is_directory=True)  # like macOS /var -> /private/var
        # A second hop through a symlinked ~/.local: its ../.. must be resolved physically (cd -P);
        # a logical cd would take them lexically, into the decoy directory below the link.
        hop = self.base / "hop"
        hop_kit = install(hop / "store/kit")
        (hop / "home/dot/bin").mkdir(parents=True)  # the decoy
        (hop / "home/.local").symlink_to("../store/local", target_is_directory=True)
        for top, target in (("store/local/bin", "../../dot/bin"), ("store/dot/bin", "../../kit/bin")):
            (hop / top).mkdir(parents=True)
            for tool in TOOLS:
                (hop / top / tool).symlink_to(f"{target}/{tool}")
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        interpreters = {"codex-as": [["bash"]], "claude-as": [["sh"], ["/bin/sh"]]}
        if shutil.which("dash"):
            interpreters["claude-as"].append(["dash"])
        for tool in TOOLS:
            bin_dir = self.kit / "bin"
            cases = [
                ("direct", [bin_dir / tool], None, None, self.kit),
                ("PATH lookup", ["bash", "-c", f'{tool} "$@"', "path"], None,
                 {"PATH": f"{bin_dir}{os.pathsep}{self.env['PATH']}"}, self.kit),
                ("relative", [f"./bin/{tool}"], self.kit, None, self.kit),
                ("relative upwards", [f"../kit with spaces/bin/{tool}"], elsewhere, None, self.kit),
                ("two-hop links", [linked / ".local/bin" / tool], None, None, farm_kit),
                ("symlinked directory", [alias / "kit with spaces/bin" / tool], None, None, self.kit),
                ("second hop through a symlinked directory", [hop / "home/.local/bin" / tool], None, None, hop_kit),
            ]
            for interpreter in interpreters[tool]:
                cases.append((f"{interpreter[0]} path", [*interpreter, bin_dir / tool], None, None, self.kit))
                cases.append((f"{interpreter[0]} name in cwd", [*interpreter, tool], bin_dir, None, self.kit))
                cases.append((f"{interpreter[0]} two-hop links", [*interpreter, linked / ".local/bin" / tool],
                              None, None, farm_kit))
                cases.append((f"{interpreter[0]} second hop through a symlinked directory",
                              [*interpreter, hop / "home/.local/bin" / tool], None, None, hop_kit))
            for label, command, cwd, env, root in cases:
                with self.subTest(tool=tool, case=label):
                    self.assert_resolves(command, root, cwd, env)
        self.assertEqual(self.records(), [], "resolution ran a native CLI")

    def chain(self, name, length, target):
        """LENGTH links, each to the next, the last to TARGET; returns the first."""
        links = [self.base / "chain" / f"{name}-{index}" for index in range(length)]
        links[0].parent.mkdir(exist_ok=True)
        for link, following in zip(links, [*links[1:], target]):
            link.symlink_to(following.name if following.parent == link.parent else following)
        return links[0]

    def test_symlink_loops_and_unresolvable_paths_fail_with_one_message(self):
        # The kernel refuses to open more than 40 links (32 on macOS), so the shell
        # runs the script text with $0 set to the chain, as it does for a link
        # that changes while the launcher resolves it.
        for tool, shell in (("codex-as", "bash"), ("claude-as", "sh")):
            text = (self.kit / "bin" / tool).read_text()
            loop = f"{tool}: launcher symlink loop (more than 40 links); reinstall the helper.\n"
            with self.subTest(tool=tool, case="40 links"):
                result = self.run_tool([shell, "-c", text, self.chain(tool + "-40", 40, self.kit / "bin" / tool),
                                        "--show-config"])
                self.assertEqual(result.returncode, 0, result.stderr)
            for label, start in (("41 links", self.chain(tool + "-41", 41, self.kit / "bin" / tool)),
                                 ("cycle", self.chain(tool + "-cycle", 2, self.base / "chain" / f"{tool}-cycle-0"))):
                with self.subTest(tool=tool, case=label):
                    result = self.run_tool([shell, "-c", text, start, "--show-config"])
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", loop))
            with self.subTest(tool=tool, case="not on PATH"):
                result = self.run_tool([shell, "-c", text, tool + "-missing", "A"])
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "", f"{tool}: cannot find this launcher ({tool}-missing) on PATH.\n"))
            if os.geteuid() != 0:
                with self.subTest(tool=tool, case="unsearchable directory"):
                    locked = self.base / f"locked {tool}"
                    locked.mkdir()
                    (locked / tool).symlink_to(self.kit / "bin" / tool)
                    locked.chmod(0)
                    self.addCleanup(locked.chmod, 0o700)
                    result = self.run_tool([shell, "-c", text, locked / tool, "A"])
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
                    self.assertRegex(result.stderr, rf"^{tool}: cannot resolve the launcher (link|directory) ")
        self.assertEqual(self.records(), [])

    def test_incomplete_installs_name_the_root_without_a_traceback(self):
        lone = self.base / "lone copy"
        for tool in TOOLS:
            write(lone / "bin" / tool, (ROOT / "bin" / tool).read_text(), 0o700)
            for args in (["--show-config"], ["A"]):
                with self.subTest(tool=tool, args=args):
                    result = self.run_tool([lone / "bin" / tool, *args])
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (1, "", f"{tool}: incomplete install at {lone} (missing lib/{tool}/launch.py)\n"))
        self.assertEqual(self.run_tool([lone / "bin/codex-as", "-bad"]).returncode, 2, "the name check comes first")
        partial = install(self.base / "partial kit")
        shutil.rmtree(partial / "lib/coding-agent-kit")
        (partial / "lib/codex-as/layout.py").unlink()
        for command in ([partial / "bin/codex-as", "--show-config"], [partial / "bin/codex-as", "A", "exec", "x"],
                        [partial / "bin/claude-as", "--list"], [partial / "bin/claude-as", "work"]):
            with self.subTest(command=command[-2:]):
                result = self.run_tool(command)
                tool = "claude-as" if "claude-as" in str(command[0]) else "codex-as"
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "", f"{tool}: incomplete install at {partial}\n"))
        self.assertEqual(self.records(), [])

    def test_a_launch_of_a_kit_without_reserve_py_names_the_root(self):
        """Both launchers load lib/coding-agent-kit/reserve.py for every launch, with a reserve or without
        one: a kit copy without it refuses in one line, without a traceback and before any native CLI."""
        (self.kit / "lib/coding-agent-kit/reserve.py").unlink()
        for tool, args in (("codex-as", ["A", "exec", "x"]), ("claude-as", ["work"])):
            for flags in ([], ["--reserve-5h", "10"], ["--reserve-5h", "off", "--reserve-weekly", "off"]):
                with self.subTest(tool=tool, flags=flags):
                    result = self.run_tool([self.kit / "bin" / tool, *flags, *args])
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (1, "", f"{tool}: incomplete install at {self.kit}\n"))
        self.assertEqual(self.records(), [])

    def test_a_kit_without_guard_launch_py_names_the_root(self):
        """Both launchers load lib/coding-agent-kit/guard_launch.py for every launch, with a reserve or without
        one, and codex-as also for its metadata queries: a kit copy without it refuses in one line, without a
        traceback and before any native CLI."""
        (self.kit / "lib/coding-agent-kit/guard_launch.py").unlink()
        commands = [(tool, [*flags, *args]) for tool, args in (("codex-as", ["A", "exec", "x"]), ("claude-as", ["work"]))
                    for flags in ([], ["--reserve-5h", "10"], ["--reserve-5h", "off", "--reserve-weekly", "off"])]
        commands += [("codex-as", query) for query in (["--show-config"], ["--list"], ["--labels"], ["--info", "A"])]
        for tool, args in commands:
            with self.subTest(tool=tool, args=args):
                result = self.run_tool([self.kit / "bin" / tool, *args])
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "", f"{tool}: incomplete install at {self.kit}\n"))
        self.assertEqual(self.records(), [])

    def test_metadata_queries_start_nothing_and_ignore_launch_policy(self):
        shutil.rmtree(self.home / ".codex")
        # Safe but unusable credentials: a query that opened one would fail.
        write(self.home / ".secrets/codex-A.json", "not JSON")
        write(self.home / ".secrets/claude-work", "not a token\n")
        before = snapshot(self.home)
        # Conflicting variables stop a launch in preflight; the queries never run it.
        env = {"OPENAI_API_KEY": "fabricated-access-conflict", "CLAUDE_CODE_OAUTH_TOKEN": "fabricated-access-conflict",
               "CODEX_HOME": str(self.base / "elsewhere")}
        for tool, names in (("codex-as", "A\n"), ("claude-as", "work\n")):
            with self.subTest(tool=tool):
                result = self.run_tool([self.kit / "bin" / tool, "--list"], env)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, names, ""))
                result = self.run_tool([self.kit / "bin" / tool, "--show-config"], env)
                self.assertEqual(result.returncode, 0, result.stderr)
                key = "codex" if tool == "codex-as" else "claude"
                expected = [f"config = {self.home}/.config/coding-agent-kit/config.toml (not found; defaults)",
                            f"{key} = {key} ({self.fakes / key})"]
                if tool == "codex-as":
                    expected.append(f"codex_home = {self.home}/.codex")
                self.assertEqual(result.stdout.splitlines(), [*expected, f"secrets_dir = {self.home}/.secrets"])
                # Account metadata: read only from the state directory, which none of these creates.
                name = names.strip()
                label = "codex-A.json" if tool == "codex-as" else "claude-work.json"
                result = self.run_tool([self.kit / "bin" / tool, "--labels"], env)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, names, ""))
                result = self.run_tool([self.kit / "bin" / tool, "--info", name], env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[0], f"{name} ({'Codex' if tool == 'codex-as' else 'Claude'})")
                self.assertIn("not recorded yet", result.stdout)
                result = self.run_tool([self.kit / "bin" / tool, "--info", "missing"], env)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", f"{tool}: no account missing.\n"))
                self.assertFalse(os.path.lexists(self.home / ".local/state"), label)
                for full, short in ((["--list"], ["-l"]), (["--info", name], ["-i", name]),
                                    (["--info", "missing"], ["-i", "missing"])):
                    with self.subTest(tool=tool, args=short):
                        expected = self.run_tool([self.kit / "bin" / tool, *full], env)
                        result = self.run_tool([self.kit / "bin" / tool, *short], env)
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (expected.returncode, expected.stdout, expected.stderr))
        self.assertEqual(snapshot(self.home), before, "a metadata query wrote to HOME")
        self.assertEqual(self.records(), [], "a metadata query started a native CLI")
        # A query takes no arguments, except --info and --label.
        for tool, code, cases in (
                ("codex-as", 2, (["--show-config", "--show-config"], ["-l", "x"], ["--list", "x"], ["--labels", "A"],
                                 ["-i"], ["--info"], ["--info", "A", "x"], ["-i", "A", "x"], ["-i", "-A"], ["--info", "-A"])),
                ("claude-as", 1, (["--info"], ["--info", "work", "x"], ["--info", "-x"], ["-i"], ["-i", "-x"],
                                  ["-l", "x"], ["--labels", "work"], ["--label"], ["--label", "work", "x", "y"]))):
            for args in cases:
                with self.subTest(tool=tool, args=args):
                    result = self.run_tool([self.kit / "bin" / tool, *args])
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (code, "", INVALID.format(tool=tool)))
        # No prefix abbreviation: a mistyped option is a dash word, never an account.
        for tool, code in (("codex-as", 2), ("claude-as", 1)):
            for word in ("--list-account", "--lis", "--inf", "--version-x"):
                with self.subTest(tool=tool, word=word):
                    result = self.run_tool([self.kit / "bin" / tool, word])
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (code, "", NOT_OPTION.format(tool=tool, word=word)))
        self.assertEqual(self.run_tool([self.kit / "bin/codex-as", "--label", "A", "x"]).stderr,
                         NOT_OPTION.format(tool="codex-as", word="--label"), "--label is claude-as's alone")
        self.assertEqual(self.records(), [])

    def test_removed_query_spellings_have_no_side_effects(self):
        before = snapshot(self.home)
        for tool, code in (("codex-as", 2), ("claude-as", 1)):
            for args in (["--list-accounts"], ["--account-labels"], ["--account-info", "A"],
                         ["--set-label", "work", "private"]):
                with self.subTest(tool=tool, args=args):
                    result = self.run_tool([self.kit / "bin" / tool, *args])
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (code, "", NOT_OPTION.format(tool=tool, word=args[0])))
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.records(), [])

    def test_native_dash_words_are_refused_with_a_hint_and_start_nothing(self):
        # A dash word in argument 1 is never an account name; native options go after NAME.
        before = snapshot(self.home)
        for tool, code in (("codex-as", 2), ("claude-as", 1)):
            for word in NATIVE_DASH_WORDS:
                for args in ([word], [word, "value"], [word, "A", "exec"]):
                    with self.subTest(tool=tool, args=args):
                        result = self.run_tool([self.kit / "bin" / tool, *args])
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (code, "", NOT_OPTION.format(tool=tool, word=word)))
            # A word that is not plain text is never echoed back to the terminal.
            for word in ("-\x1b]0;title\x07", "-c\nx", "-c x"):
                with self.subTest(tool=tool, word=word):
                    result = self.run_tool([self.kit / "bin" / tool, word])
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (code, "", INVALID.format(tool=tool)))
            # Only the part before the first = is echoed, since a value or a secret may be attached, and
            # none that holds sk- in any case or that names an own option, which the hint would deny.
            for args, word in (([f"--token={CLAUDE_TOKEN}"], "--token"), ([f"-cOPENAI_API_KEY={OPENAI_KEY}"], "-cOPENAI_API_KEY"),
                               (["-c", f"OPENAI_API_KEY={OPENAI_KEY}"], "-c"), ([f"--{CLAUDE_TOKEN}"], None),
                               ([f"-{OPENAI_KEY.upper()}=x"], None), ([f"--key={OPENAI_KEY}=x"], "--key"),
                               ([f"--info={CLAUDE_TOKEN}"], None), ([f"-i={OPENAI_KEY}"], None), (["--version=x"], None)):
                with self.subTest(tool=tool, word=word, args=len(args)):
                    result = self.run_tool([self.kit / "bin" / tool, *args])
                    expected = NOT_OPTION.format(tool=tool, word=word) if word else INVALID.format(tool=tool)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (code, "", expected))
                    for secret in ("fabricated", "sk-", "SK-"):
                        self.assertNotIn(secret, result.stdout + result.stderr)
        self.assertEqual(self.run_tool([self.kit / "bin/codex-as", "--label=x"]).stderr,
                         NOT_OPTION.format(tool="codex-as", word="--label"), "--label is claude-as's alone")
        self.assertEqual(self.run_tool([self.kit / "bin/claude-as", "--label=x"]).stderr, INVALID.format(tool="claude-as"))
        # Run directly, the Python side of codex-as says the same.
        for args, word in ((["-c", "x"], "-c"), ([f"--token={OPENAI_KEY}"], "--token"), ([f"--{OPENAI_KEY}"], None),
                           ([f"--info={OPENAI_KEY}"], None)):
            with self.subTest(python=word):
                result = self.run_tool(["python3", "-I", "-B", self.kit / "lib/codex-as/launch.py", *args])
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "", NOT_OPTION.format(tool="codex-as", word=word) if word
                                  else INVALID.format(tool="codex-as")))
        self.assertEqual(snapshot(self.home), before, "a refused dash word wrote to HOME")
        self.assertEqual(self.records(), [], "a refused dash word started a native CLI")

    def test_version_names_the_release_and_how_the_kit_is_installed(self):
        version = release()
        checkout = install(self.base / "checkout")
        (checkout / ".git").mkdir()
        submodule = install(self.base / "submodule")
        write(submodule / ".git", "gitdir: ../.git/modules/kit\n")
        lone = self.base / "lone"
        managed = self.base / "managed root"
        tree = install(managed / "releases/v0.7.3")
        write(managed / "channel", "0.7\n")
        (managed / "current").symlink_to("releases/v0.7.3")
        linked = self.base / "linked bin"
        linked.mkdir()
        old_root = self.base / "old root"
        install(old_root / "releases/v0.6.9")  # no channel file
        odd = self.base / "odd root"
        commits = ["main-" + "1a" * n for n in (20, 32)]
        malformed = ("v0.7", "v0.7.3.1", "0.7.3", "v0.7.x", ".tmp.v0.7.3.12",
                     "main-abc", "main-" + "z" * 40, "main-" + "a" * 41)
        for name in (*malformed, *commits):
            install(odd / "releases" / name, ("bin",))
        write(odd / "channel", "0.7\n")
        bad_channel = self.base / "bad channel"
        install(bad_channel / "releases/v0.7.3", ("bin",))
        write(bad_channel / "channel", "0.7.3\n")
        before = snapshot(self.base)
        for tool in TOOLS:
            write(lone / "bin" / tool, (ROOT / "bin" / tool).read_text(), 0o700)
            (linked / tool).symlink_to(managed / "current/bin" / tool)
            cases = [
                ("copied files", self.kit / "bin" / tool, f"files {self.kit}"),
                ("checkout", checkout / "bin" / tool, f"checkout {checkout}"),
                ("submodule checkout", submodule / "bin" / tool, f"checkout {submodule}"),
                ("lone copy", lone / "bin" / tool, f"files {lone}"),
                ("managed release", tree / "bin" / tool, "managed v0.7.3, channel 0.7"),
                ("managed link", linked / tool, "managed v0.7.3, channel 0.7"),
                ("no channel file", old_root / "releases/v0.6.9/bin" / tool, "managed v0.6.9"),
                ("malformed channel", bad_channel / "releases/v0.7.3/bin" / tool, "managed v0.7.3"),
                *((f"managed commit: {name}", odd / "releases" / name / "bin" / tool,
                   f"managed {name}, channel main") for name in commits),
                *((f"not a release: {name}", odd / "releases" / name / "bin" / tool, f"files {odd}/releases/{name}")
                  for name in malformed),
            ]
            for label, command, form in cases:
                for flag in VERSION_FLAGS:
                    with self.subTest(tool=tool, case=label, flag=flag):
                        # Plain output, never styled, whatever the colour settings say.
                        result = self.run_tool([command, flag], {"CODING_AGENT_KIT_COLOR": "always"})
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (0, f"coding-agent-kit {version} ({form})\n", ""))
            with self.subTest(tool=tool, case="symlink loop"):
                loop = self.base / f"{tool} loop"
                loop.symlink_to(loop)
                shell = "bash" if tool == "codex-as" else "sh"
                result = self.run_tool([shell, "-c", (ROOT / "bin" / tool).read_text(), loop, "--version"])
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (0, f"coding-agent-kit {version} (unknown)\n", ""))
            # Only alone: with arguments a version flag is an invalid account name.
            for flag in VERSION_FLAGS:
                for args in ([flag, "x"], [flag, "--version"]):
                    with self.subTest(tool=tool, args=args):
                        result = self.run_tool([self.kit / "bin" / tool, *args])
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (2 if tool == "codex-as" else 1, "", INVALID.format(tool=tool)))
        for tool in TOOLS:
            (linked / tool).unlink()
            (lone / "bin" / tool).unlink()
            (self.base / f"{tool} loop").unlink()
        (lone / "bin").rmdir()
        lone.rmdir()
        self.assertEqual(snapshot(self.base), before, "--version wrote a file")
        self.assertEqual(self.records(), [], "--version started a native CLI")
        self.assertIn("NAME --version prints the Codex version", self.run_tool([self.kit / "bin/codex-as", "-h"]).stdout)
        self.assertIn("NAME --version prints the Claude Code version",
                      self.run_tool([self.kit / "bin/claude-as", "-h"]).stdout)

    def completion(self, shell, tool, home, env=None):
        env = (env or {}) | {"HOME": str(home), "PATH": os.pathsep.join((str(home / ".local/bin"), self.env["PATH"]))}
        if shell == "bash":
            function = "_" + tool.replace("-", "_")
            script = (f'source "$HOME/.local/share/bash-completion/completions/{tool}"; COMP_WORDS=({tool} ""); '
                      f'COMP_CWORD=1; {function}; [ "${{#COMPREPLY[@]}}" -eq 0 ] || printf "%s\\n" "${{COMPREPLY[@]}}"')
            return self.run_tool(["bash", "--noprofile", "--norc", "-c", script], env)
        script = ('_describe() { [[ $1 == -t ]] || return 0; shift 2; shift; print -rl -- "${(@P)1}"; }; '
                  f'CURRENT=2; words=({tool} ""); source "$HOME/.oh-my-zsh/custom/completions/_{tool}"')
        return self.run_tool(["zsh", "-f", "-c", script], env)

    def test_bad_configuration_gives_empty_listings_and_completions(self):
        linked = self.base / "linked home"
        self.linked_home(linked)
        missing = self.base / "missing.toml"
        shells = [shell for shell in ("bash", "zsh") if shutil.which(shell)]
        # Each case names what its one error line must say, so none passes on another's error.
        for label, env, prepare, named in (
                ("missing explicit file", {"CODING_AGENT_KIT_CONFIG": str(missing)}, None, str(missing)),
                ("invalid value", {}, lambda: self.configure('secrets_dir = "relative"\n', linked), "secrets_dir"),
                ("insecure secrets", {}, lambda: ((linked / ".config/coding-agent-kit/config.toml").unlink(),
                                                  (linked / ".secrets").chmod(0o755)), "0700")):
            if prepare:
                prepare()
            for tool in TOOLS:
                with self.subTest(case=label, tool=tool):
                    result = self.run_tool([linked / ".local/bin" / tool, "--list"], env | {"HOME": str(linked)})
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
                    self.assertTrue(result.stderr.startswith(tool + ": "), result.stderr)
                    self.assertIn(named, result.stderr)
                    if label != "insecure secrets":
                        result = self.run_tool([linked / ".local/bin" / tool, "--show-config"], env | {"HOME": str(linked)})
                        self.assertEqual((result.returncode, result.stdout), (1, ""))
                    for shell in shells:
                        result = self.completion(shell, tool, linked, env)
                        # zsh completion functions return 1 for no matches.
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (0 if shell == "bash" else 1, "", ""), shell)
        self.assertEqual(self.records(), [])

    def test_linked_install_completions_follow_the_configuration(self):
        linked = self.base / "linked home"
        self.linked_home(linked)
        shells = [shell for shell in ("bash", "zsh") if shutil.which(shell)]
        for names, prepare in ((("A", "work"), None), (("Z", "vault"), self.alternate_secrets)):
            if prepare:
                prepare(linked)
            for tool, name in zip(TOOLS, names):
                with self.subTest(tool=tool, names=names):
                    env = {"HOME": str(linked)}
                    result = self.run_tool([linked / ".local/bin" / tool, "--list"], env)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, name + "\n", ""))
                    for shell in shells:
                        result = self.completion(shell, tool, linked)
                        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, name + "\n", ""), shell)
        self.assertEqual(self.records(), [])

    def complete(self, shell, tool, home, words, prelude=""):
        """What SHELL's completion of TOOL offers for WORDS, the last one the word being completed;
        zsh prints the group of each _describe call in brackets before its entries. PRELUDE runs
        first, for example to define a native completion function."""
        env = {"HOME": str(home), "PATH": os.pathsep.join((str(home / ".local/bin"), self.env["PATH"]))}
        line = " ".join(shlex.quote(word) for word in (tool, *words))
        if shell == "bash":
            function = "_" + tool.replace("-", "_")
            script = (f'{prelude}source "$HOME/.local/share/bash-completion/completions/{tool}"; COMP_WORDS=({line}); '
                      f'COMP_CWORD={len(words)}; {function}; '
                      '[ "${#COMPREPLY[@]}" -eq 0 ] || printf "%s\\n" "${COMPREPLY[@]}"')
            return self.run_tool(["bash", "--noprofile", "--norc", "-c", script], env)
        script = (f'{prelude}_describe() {{ [[ $1 == -t ]] || return 0; print -r -- "[$3]"; print -rl -- "${{(@P)4}}"; }}; '
                  f'CURRENT={len(words) + 1}; words=({line}); source "$HOME/.oh-my-zsh/custom/completions/_{tool}"')
        return self.run_tool(["zsh", "-f", "-c", script], env)

    def test_completions_use_only_the_public_listing_queries(self):
        for tool in TOOLS:
            for path, spelling in ((ROOT / "completions/bash" / tool, "--list"),
                                   (ROOT / f"completions/zsh/_{tool}", "--labels")):
                with self.subTest(path=str(path.relative_to(ROOT))):
                    calls = re.findall(rf"\bcommand {tool} (\S+)", path.read_text())
                    self.assertTrue(calls, f"{path.name} never queries {tool}")
                    self.assertEqual(set(calls), {spelling})

    def test_completions_hand_only_the_arguments_after_name_to_the_native_completion(self):
        # A native completion function that offers a word whenever it is called: after NAME it
        # is called with the native words, after an own option and its arguments it never is.
        linked = self.base / "linked home"
        self.linked_home(linked)
        native = {"bash": '{0}() {{ COMPREPLY=("native:${{COMP_WORDS[*]}}:$COMP_CWORD"); }}; ',
                  "zsh": '{0}() {{ print -r -- "native:${{words[*]}}:$CURRENT"; }}; '}
        cases = (("codex-as", ["A", "exec", ""], "codex exec "), ("claude-as", ["work", "--print", ""], "claude --print "),
                 ("codex-as", ["--info", "A", ""], None), ("codex-as", ["-i", "A", "x", ""], None),
                 ("codex-as", ["-x", "A", ""], None), ("claude-as", ["--info", "work", ""], None),
                 ("claude-as", ["--label", "work", ""], None), ("claude-as", ["--label", "work", "x", ""], None))
        for shell in [shell for shell in ("bash", "zsh") if shutil.which(shell)]:
            for tool, words, delegated in cases:
                with self.subTest(shell=shell, tool=tool, words=words):
                    prelude = native[shell].format("_" + tool.removesuffix("-as"))
                    result = self.complete(shell, tool, linked, words, prelude)
                    if delegated is None:
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (0 if shell == "bash" else 1, "", ""))
                    else:
                        cword = len(words) - 1 if shell == "bash" else len(words)
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (0, f"native:{delegated}:{cword}\n", ""))
        self.assertEqual(self.records(), [], "completion started a native CLI")

    def test_completions_offer_the_kit_options_and_accounts_after_info(self):
        linked = self.base / "linked home"
        self.linked_home(linked)
        state = linked / ".local/state/coding-agent-kit/accounts"
        state.mkdir(parents=True, mode=0o700)
        write(state / "codex-A.json", json.dumps({"email": "alice@example.com"}))
        write(state / "claude-work.json", json.dumps({"label": "Work: billing"}))
        before = snapshot(linked)
        flags = ["--reserve-5h", "--reserve-weekly"]
        codex_options = ["--help", "--version", "--list", "--info", "--labels", "--show-config", "--windows", *flags]
        claude_options = ["--help", "--version", "--list", "--info", "--labels", "--label", "--show-config",
                          *flags]
        bash = [
            ("codex-as", ["-"], codex_options), ("codex-as", ["--l"], ["--list", "--labels"]),
            ("claude-as", ["-"], claude_options), ("claude-as", ["--la"], ["--labels", "--label"]),
            ("codex-as", [""], ["A"]), ("claude-as", [""], ["work"]),
            *(("codex-as", [option, ""], ["A"]) for option in ("--info", "-i", "--windows")),
            *(("claude-as", [option, ""], ["work"]) for option in ("--info", "-i", "--label")),
            # After an own option and its arguments nothing is native: nothing to offer.
            ("codex-as", ["--info", "A", ""], []), ("codex-as", ["--list", ""], []), ("codex-as", ["-x", ""], []),
            ("codex-as", ["--label", ""], []), ("claude-as", ["--label", "work", ""], []),
            ("claude-as", ["--list", "--"], []),
            # After NAME the native arguments, as before.
            ("codex-as", ["A", "--v"], ["--version"]), ("claude-as", ["work", "--p"], ["--print"]),
        ]
        for tool, words, expected in bash:
            with self.subTest(shell="bash", tool=tool, words=words):
                result = self.complete("bash", tool, linked, words)
                self.assertEqual((result.returncode, result.stdout.splitlines(), result.stderr), (0, expected, ""))
        if shutil.which("zsh"):
            flags = ["--reserve-5h:keep this percentage of the 5-hour limit",
                     "--reserve-weekly:keep this percentage of the weekly limit"]
            codex = ["[codex-as options]", "--help:show this help", "--version:show the kit version",
                     "--list:list the account names", "--info:show the last-seen details of an account",
                     "--labels:list the accounts with their emails", "--show-config:show the configuration in effect",
                     "--windows:manage configured window starts", *flags]
            claude = ["[claude-as options]", "--help:show this help", "--version:show the kit version",
                      "--list:list the account names", "--info:show the last-seen details of an account",
                      "--labels:list the accounts with their labels", "--label:set or clear the label of an account",
                      "--show-config:show the configuration in effect", *flags]
            zsh = [
                ("codex-as", ["-"], 0, codex), ("claude-as", ["--"], 0, claude),
                ("codex-as", [""], 0, ["[Codex accounts]", "A:alice@example.com"]),
                *(("codex-as", [option, ""], 0, ["[Codex accounts]", "A:alice@example.com"])
                  for option in ("--info", "-i", "--windows")),
                *(("claude-as", [option, ""], 0, ["[Claude accounts]", "work:Work: billing"])
                  for option in ("--info", "-i", "--label")),
                ("codex-as", ["--info", "A", ""], 1, []), ("codex-as", ["--labels", ""], 1, []),
                ("claude-as", ["--label", "work", ""], 1, []), ("codex-as", ["-x", ""], 1, []),
            ]
            for tool, words, code, expected in zsh:
                with self.subTest(shell="zsh", tool=tool, words=words):
                    result = self.complete("zsh", tool, linked, words)
                    self.assertEqual((result.returncode, result.stdout.splitlines(), result.stderr), (code, expected, ""))
        self.assertEqual(snapshot(linked), before, "completion wrote to HOME")
        self.assertEqual(self.records(), [], "completion started a native CLI")

    @unittest.skipUnless(shutil.which("zsh"), "zsh not installed")
    def test_zsh_completion_describes_accounts_by_their_email_or_label(self):
        linked = self.base / "linked home"
        self.linked_home(linked)
        state = linked / ".local/state/coding-agent-kit/accounts"
        state.mkdir(parents=True, mode=0o700)
        write(state / "codex-A.json", json.dumps({"email": "alice@example.com"}))
        write(state / "claude-work.json", json.dumps({"label": "Work: billing"}))
        for tool, expected in (("codex-as", "A:alice@example.com\n"), ("claude-as", "work:Work: billing\n")):
            with self.subTest(tool=tool):
                result = self.completion("zsh", tool, linked)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, ""))
                # Bash completes bare names.
                result = self.completion("bash", tool, linked)
                self.assertEqual(result.stdout, expected.split(":")[0] + "\n")
        self.assertEqual(self.records(), [])

    def alternate_secrets(self, home):
        secrets = home / "vault"
        secrets.mkdir(mode=0o700)
        self.credentials(secrets, "Z")
        write(secrets / "claude-vault", CLAUDE_TOKEN + "\n")
        self.configure('secrets_dir = "~/vault"\n', home)

    def test_codex_as_uses_the_configured_paths_and_executable(self):
        state, vault, tools = self.base / "state", self.base / "vault", self.base / "tools dir"
        root, secrets = state / "codex root", vault / "secrets"
        for directory in (state, root, vault, secrets):
            directory.mkdir(mode=0o700)
        self.credentials(secrets, "A")
        write(root / "config.toml", 'model = "configured-model"\n')
        tools.mkdir()
        shutil.copy2(self.fakes / "codex", tools / "my codex")
        self.configure(f'codex = "{tools}/my codex"\ncodex_home = "{root}/"\nsecrets_dir = "{secrets}"\n')
        native = snapshot(self.home / ".codex")
        result = self.run_tool([self.kit / "bin/codex-as", "A", "exec", "prompt"])
        self.assertEqual(result.returncode, 0, result.stderr)
        record = self.records()[-1]
        self.assertEqual(record["argv"][0], f"{tools}/my codex")
        self.assertEqual((record["env"]["CODEX_HOME"], record["env"]["CODEX_SQLITE_HOME"]),
                         (f"{root}/accounts/A", str(root)))
        self.assertEqual(os.readlink(root / "accounts/A/auth.json"), f"{secrets}/codex-A.json")
        self.assertEqual(os.readlink(root / "accounts/A/config.toml"), f"{root}/config.toml")
        self.assertEqual(snapshot(self.home / ".codex"), native, "the default root was used")
        # Rootless commands, an inherited CODEX_HOME and -p follow codex_home.
        self.assertEqual(self.run_tool([self.kit / "bin/codex-as", "A", "--help"]).returncode, 0)
        self.assertEqual(self.records()[-1]["env"]["CODEX_HOME"], str(root))
        self.assertEqual(self.run_tool([self.kit / "bin/codex-as", "A", "exec", "x"], {"CODEX_HOME": str(root)}).returncode, 0)
        count = len(self.records())
        result = self.run_tool([self.kit / "bin/codex-as", "A", "exec", "x"], {"CODEX_HOME": str(self.home / ".codex")})
        self.assertIn("CODEX_HOME conflicts", result.stderr)
        write(root / "work.config.toml", 'model = "work"\n')
        self.assertEqual(self.run_tool([self.kit / "bin/codex-as", "A", "-p", "work", "exec", "x"]).returncode, 0)
        self.assertEqual(os.readlink(root / "accounts/A/work.config.toml"), f"{root}/work.config.toml")
        # Preflight reads the configured root's config, not ~/.codex/config.toml.
        write(self.home / ".codex/config.toml", 'model_provider = "elsewhere"\n')
        self.assertEqual(self.run_tool([self.kit / "bin/codex-as", "A", "exec", "x"]).returncode, 0)
        write(root / "config.toml", 'model_provider = "elsewhere"\n')
        self.assertIn("another model provider", self.run_tool([self.kit / "bin/codex-as", "A", "exec", "x"]).stderr)
        write(root / "config.toml", 'model = "configured-model"\n')
        # Both parents must be private to the user (group write: PrivateGroupDirectories).
        for parent in (state, vault):
            with self.subTest(parent=parent.name):
                parent.chmod(0o707)
                result = self.run_tool([self.kit / "bin/codex-as", "A", "exec", "x"])
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, f"codex-as: {parent}: directory must not be writable by other users "
                                 "(other write, or group write by a group that is not your private group); run "
                                 f"chmod go-w {shlex.quote(str(parent))}.\n")
                parent.chmod(0o700)
        self.assertEqual(len(self.records()), count + 2)
        self.configure(f'codex = "{tools}/missing codex"\n')
        result = self.run_tool([self.kit / "bin/codex-as", "A", "exec", "x"])
        self.assertEqual(result.stderr, f"codex-as: the configured codex executable {tools}/missing codex was not found.\n")

    def test_claude_as_uses_the_configured_secrets_and_executable(self):
        vault, tools = self.base / "vault", self.base / "tools dir"
        secrets = vault / "secrets"
        for directory in (vault, secrets, tools):
            directory.mkdir(mode=0o700)
        write(secrets / "claude-work", CLAUDE_TOKEN + "\n")
        shutil.copy2(self.fakes / "claude", tools / "claude-limited")
        self.configure(f'claude = "{tools}/claude-limited"\nsecrets_dir = "{secrets}"\n')
        (self.home / ".secrets/claude-work").unlink()
        result = self.run_tool([self.kit / "bin/claude-as", "work", "-p", "hello"])
        self.assertEqual(result.returncode, 0, result.stderr)
        record = self.records()[-1]
        self.assertEqual(record["argv"], [f"{tools}/claude-limited", "-p", "hello"])
        self.assertEqual(record["token"], hashlib.sha256(CLAUDE_TOKEN.encode()).hexdigest())
        self.assertEqual(self.run_tool([self.kit / "bin/claude-as", "--list"]).stdout, "work\n")
        vault.chmod(0o750)
        self.assertEqual(self.run_tool([self.kit / "bin/claude-as", "work"]).stderr, "")
        vault.chmod(0o707)  # group write: PrivateGroupDirectories
        result = self.run_tool([self.kit / "bin/claude-as", "work"])
        self.assertEqual(result.stderr, f"claude-as: {vault} must not be writable by other users (other write, or group "
                         "write by a group that is not your private group); run chmod go-w "
                         f"{shlex.quote(str(vault))}.\n")
        vault.chmod(0o700)
        secrets.chmod(0o750)
        result = self.run_tool([self.kit / "bin/claude-as", "work"])
        self.assertEqual(result.stderr, f"claude-as: {secrets} must be an owned, real directory with permissions 0700.\n")
        secrets.chmod(0o700)
        self.configure(f'claude = "{tools}/missing claude"\nsecrets_dir = "{secrets}"\n')
        result = self.run_tool([self.kit / "bin/claude-as", "work"])
        self.assertEqual(result.stderr, f"claude-as: the configured claude executable {tools}/missing claude was not found.\n")
        self.assertEqual(len(self.records()), 2)

    def test_unknown_keys_warn_once_and_the_launch_continues(self):
        self.configure('future_key = "x"\n')
        warning = f"{{tool}}: {self.home}/.config/coding-agent-kit/config.toml: unknown key future_key ignored\n"
        for tool, args in (("codex-as", ["A", "exec", "x"]), ("claude-as", ["work"])):
            with self.subTest(tool=tool):
                result = self.run_tool([self.kit / "bin" / tool, *args])
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (0, "stdout sentinel\n", warning.format(tool=tool)))

    def test_a_claude_auth_table_warns_and_claude_as_launches_with_its_setup_token(self):
        """A file of a kit that had native login still launches: [claude_auth] is an unknown key, and a
        name it set to native login runs with its setup-token like any other."""
        self.configure('[claude_auth.accounts.work]\nmode = "native-login"\n')
        warning = f"claude-as: {self.home}/.config/coding-agent-kit/config.toml: unknown key claude_auth ignored\n"
        result = self.run_tool([self.kit / "bin/claude-as", "work", "-p", "x"])
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "stdout sentinel\n", warning))
        (record,) = self.records()
        self.assertEqual(record["argv"][1:], ["-p", "x"])
        self.assertEqual(record["token"], hashlib.sha256(CLAUDE_TOKEN.encode()).hexdigest())
        self.assertNotIn("CLAUDE_CONFIG_DIR", record["env"])
        self.assertFalse((self.home / ".secrets/native-claude-accounts").exists())

    def test_configuration_problems_print_one_line_without_a_traceback(self):
        file = self.configure("")
        commands = (("codex-as", [self.kit / "bin/codex-as", "--show-config"]),
                    ("codex-as", [self.kit / "bin/codex-as", "--list"]),
                    ("codex-as", [self.kit / "bin/codex-as", "A", "exec", "x"]),
                    ("claude-as", [self.kit / "bin/claude-as", "--show-config"]),
                    ("claude-as", [self.kit / "bin/claude-as", "work", "-p", "x"]))
        for label, text in (("nesting", "x = " + "[" * 5000 + "]" * 5000), ("integer", "x = " + "7" * 5000),
                            ("control character", 'claude = "/opt/claude\\u001b[2J"')):
            self.configure(text + "\n")
            reason = "claude: must not contain control characters" if label == "control character" else "invalid TOML"
            for tool, command in commands:
                with self.subTest(label, command=command[-2:]):
                    result = self.run_tool(command)
                    self.assertEqual((result.returncode, result.stdout), (1, ""), result.stderr)
                    self.assertRegex(result.stderr, "^" + re.escape(f"{tool}: {file}: {reason}")
                                     + r"( at line \d+, column \d+)?\.\n$")
        # Errors from elsewhere, here a --settings path of an unknown user, get the generic line too.
        file.unlink()
        result = self.run_tool([self.kit / "bin/claude-as", "work", "--settings", "~no-such-kit-test-user/x.json"])
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "claude-as: missing, unreadable or malformed token/settings; no unsafe repair performed.\n"))
        self.assertEqual(self.records(), [])

    def test_a_system_error_names_the_file_and_the_reason_not_the_credential(self):
        for tool, name, args in (("codex-as", "codex", ["A", "exec", "x"]), ("claude-as", "claude", ["work", "-p", "x"])):
            with self.subTest(tool=tool):
                native = write(self.fakes / name, "#!/nonexistent/interpreter\n", 0o700)
                result = self.run_tool([self.kit / "bin" / tool, *args])
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "", f"{tool}: {native}: {os.strerror(errno.ENOENT)}; no unsafe repair performed.\n"))

    def test_no_configuration_below_a_file_and_a_missing_parent_is_named(self):
        (self.home / ".config").write_text("not a directory\n")  # no configuration file can be there
        for tool, args in (("codex-as", ["A", "exec", "x"]), ("claude-as", ["work"])):
            with self.subTest(tool=tool):
                result = self.run_tool([self.kit / "bin" / tool, *args])
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "stdout sentinel\n", ""))
        (self.home / ".config").unlink()
        count = len(self.records())
        message = "{parent} does not exist; create it, owned by you and not group or other writable.\n"
        afile = write(self.home / "afile", "a regular file\n")  # below it (ENOTDIR) nothing exists either
        for text, cases in (('codex_home = "~/missing root/codex"\n', (("codex-as", ["A", "exec", "x"], "missing root"),)),
                            ('secrets_dir = "~/missing vault/secrets"\n', (("codex-as", ["A", "exec", "x"], "missing vault"),
                                                                           ("claude-as", ["work"], "missing vault"))),
                            ('codex_home = "~/afile/x/.codex"\n', (("codex-as", ["A", "exec", "x"], "afile/x"),)),
                            ('secrets_dir = "~/afile/x/sec"\n', (("codex-as", ["A", "exec", "x"], "afile/x"),
                                                                 ("claude-as", ["work"], "afile/x")))):
            self.configure(text)
            for tool, args, parent in cases:
                with self.subTest(tool=tool, parent=parent):
                    result = self.run_tool([self.kit / "bin" / tool, *args])
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (1, "", f"{tool}: " + message.format(parent=self.home / parent)))
                    self.assertFalse((self.home / parent).exists())
                    self.assertEqual(afile.read_text(), "a regular file\n")
        self.assertEqual(len(self.records()), count)

    def golden(self, variant, flags=()):
        """Every launch scenario from a fresh HOME at one fixed path: outputs, records and HOME.
        FLAGS go before NAME in each launch (not in the queries); the results name the scenario."""
        top = self.base / "golden"
        shutil.rmtree(top, ignore_errors=True)
        top.mkdir()
        home = top / "home with spaces"
        self.make_home(home)
        write(home / ".codex/work.config.toml", 'model = "work"\n')
        if variant is not None:
            self.configure(variant, home)
        record = top / "record.jsonl"
        env = {"HOME": str(home), "FAKE_RECORD": str(record)}
        results = []
        for tool, args in (("codex-as", ["A", "exec", "prompt"]), ("codex-as", ["A", "-p", "work", "resume", "--last"]),
                           ("codex-as", ["missing", "--help"]), ("codex-as", ["--list"]),
                           ("claude-as", ["work", "-p", "hello"]), ("claude-as", ["work", "--version"]),
                           ("claude-as", ["--list"])):
            launch = args if args[0].startswith("-") else [*flags, *args]
            result = self.run_tool([self.kit / "bin" / tool, *launch], env)
            results.append((tool, args, result.returncode, result.stdout, result.stderr))
        records = [json.loads(line) for line in record.read_text().splitlines()]
        for item in records:
            # The pid claude-as passes is the claude process's own (exec), new on every run.
            pid = item.get("env", {}).get("CODING_AGENT_KIT_CLAUDE_PID")
            if pid is not None:
                self.assertRegex(pid, r"^[1-9][0-9]*$")
                item["env"]["CODING_AGENT_KIT_CLAUDE_PID"] = "<pid>"
        return results, records, snapshot(home, skip={".config"})

    def test_explicit_defaults_reproduce_the_defaults_exactly(self):
        expected = self.golden(None)
        results, records, files = expected
        self.assertEqual([result[2] for result in results], [0] * len(results), results)
        self.assertEqual(len(records), 4)  # claude --version prints; the fakes record no query
        home = self.base / "golden/home with spaces"
        self.assertEqual(files[".codex/accounts/A/auth.json"][2], f"{home}/.secrets/codex-A.json")
        self.assertEqual(records[2]["env"]["CODEX_HOME"], f"{home}/.codex")
        # Reserves resolving off change no launch either.
        for variant in (DEFAULTS_FILE, f'codex_home = "{home}//.codex/"\nsecrets_dir = "{home}/./.secrets/"\n',
                        DEFAULTS_FILE + OFF_TABLES):
            with self.subTest(variant=variant):
                self.assertEqual(self.golden(variant), expected)
        # Invocation flags that turn both reserves off launch exactly as without them, in either order,
        # also over a file that enables reserves.
        off = ["--reserve-5h", "off", "--reserve-weekly", "off"]
        for variant, flags in ((None, off), (None, off[2:] + off[:2]), (DEFAULTS_FILE + SPEC_RESERVES, off)):
            with self.subTest(variant=variant, flags=flags):
                self.assertEqual(self.golden(variant, flags), expected)

    def test_reserves_turned_off_below_a_global_reserve_launch_exactly_as_without_them(self):
        """A global reserve that the tables of the accounts launched (A and work) turn off, and a lone weekly flag
        off with the 5-hour window unset, give the plain launch: argv, environment, HOME and outputs. The
        global reserve stays on for `missing`, whose `--help` is a native query."""
        expected = self.golden(None)
        accounts_off = (DEFAULTS_FILE + '[usage_reserve]\nfive_hour = 10\nweekly = 10\n'
                        '[usage_reserve.codex_accounts.A]\nfive_hour = "off"\nweekly = "off"\n'
                        '[usage_reserve.claude_accounts.work]\nfive_hour = "off"\nweekly = "off"\n')
        for variant, flags in ((accounts_off, ()), (None, ["--reserve-weekly", "off"])):
            with self.subTest(variant=variant, flags=flags):
                self.assertEqual(self.golden(variant, flags), expected)

    def test_kit_code_reads_home_only_through_the_loader(self):
        reads = re.compile(r'os\.environ\[["\'](?:XDG_STATE_)?HOME["\']\]|environ\.get\(["\'](?:XDG_STATE_)?HOME["\']'
                           r'|getenv\(["\'](?:XDG_STATE_)?HOME["\']|Path\.home\(\)|expanduser')
        python = [path for path in ROOT.glob("lib/**/*.py") if path != ROOT / "lib/coding-agent-kit/config.py"]
        self.assertGreaterEqual(len(python), 5)
        for path in python:
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertEqual(reads.findall(path.read_text()), [])
        for path in (*ROOT.glob("bin/*"), *ROOT.glob("completions/*/*")):
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertEqual(re.findall(r"\$\{?(?:XDG_STATE_)?HOME\b", path.read_text()), [])


class ReleaseVersion(unittest.TestCase):
    """Each launcher carries the release it belongs to; the CHANGELOG names it."""

    def test_launcher_versions_equal_the_first_changelog_heading(self):
        version = release()
        for tool in TOOLS:
            with self.subTest(tool=tool):
                variable = "_" + tool.replace("-", "_") + "_version"
                found = launcher_versions((ROOT / "bin" / tool).read_text(), tool)
                self.assertEqual(found, [version], f"bin/{tool} must set {variable}={version} once")

    def test_release_tags_name_the_release(self):
        """The tag about to be created, and in CI's run on a pushed tag each tag on HEAD, name the release.

        A tag is immutable and a managed install of it prints the launchers'
        literal. KIT_RELEASE_TAG=vX.Y.Z, set before git tag vX.Y.Z tags HEAD,
        must be v plus the release that HEAD's committed CHANGELOG.md and both
        committed launchers name, whatever the work tree holds. The vX.Y.Z tags
        already on HEAD count only where GITHUB_REF_TYPE is tag: elsewhere a
        wrong one would refuse the commit of the patch that fixes it."""
        checks = release_tag_checks(ROOT, os.environ.get("KIT_RELEASE_TAG"),
                                    head_tags=os.environ.get("GITHUB_REF_TYPE") == "tag")
        if not checks:
            self.skipTest("no release tag to check; before tagging, run with KIT_RELEASE_TAG=vX.Y.Z")
        for tag, source, version in checks:
            with self.subTest(tag=tag, source=source):
                self.assertEqual(tag, "v" + version,
                                 f"{tag} is or would be a tag of HEAD, whose {source} names {version}; "
                                 f"commit the bump of CHANGELOG.md and both launchers, then check and tag "
                                 f"that commit (the work tree does not count)")

    def test_release_tag_checks_compare_each_tag_with_what_head_commits(self):
        def bump(*versions):
            """Write a release into the work tree: CHANGELOG.md and both launcher literals."""
            write(root / "CHANGELOG.md", "# Changelog\n" + "".join(f"\n## {version}\n\nText.\n" for version in versions))
            for tool in TOOLS:
                write(root / "bin" / tool, f"#!/bin/sh\n_{tool.replace('-', '_')}_version={versions[0]}\n", 0o755)

        def wanted(tag, version, launchers=None):
            """The checks of a tag about to be created on HEAD: CHANGELOG.md and each launcher."""
            launchers = launchers or {tool: version for tool in TOOLS}
            return [(tag, "HEAD:CHANGELOG.md", version),
                    *((tag, f"HEAD:bin/{tool}", launchers[tool]) for tool in TOOLS)]

        with tempfile.TemporaryDirectory() as base:
            root = Path(base, "kit")
            bump("0.7.0", "0.6.0")
            self.assertEqual(release(root), "0.7.0")
            self.assertEqual(release_tag_checks(root, head_tags=True), [], "a tree without .git has no tags")
            with self.assertRaisesRegex(AssertionError, "v0.7.0 would go on a commit, but .* is not a Git work tree"):
                release_tag_checks(root, "v0.7.0")
            git = ["git", "-C", str(root), "-c", "init.defaultBranch=main", "-c", "user.name=fixture",
                   "-c", "user.email=fixture@example.invalid"]
            env = {"PATH": os.environ["PATH"], "HOME": base, "GIT_CONFIG_NOSYSTEM": "1"}

            def run(*args):
                subprocess.run(git + list(args), env=env, check=True)

            for args in (["init", "-q"], ["add", "CHANGELOG.md", "bin"], ["commit", "-q", "-m", "release"],
                         ["tag", "v0.6.9"], ["commit", "-q", "--allow-empty", "-m", "next"], ["tag", "v0.7.0"],
                         ["tag", "-a", "-m", "annotated", "v0.7.2"], ["tag", "v0.7.3-rc1"], ["tag", "latest"]):
                run(*args)
            # v0.7.2 is a wrong tag: HEAD names 0.7.0.
            on_head = [("v0.7.0", "HEAD:CHANGELOG.md", "0.7.0"), ("v0.7.2", "HEAD:CHANGELOG.md", "0.7.0")]
            self.assertEqual(sorted(release_tag_checks(root, head_tags=True)), on_head,
                             "lightweight and annotated vX.Y.Z tags on HEAD only")
            self.assertEqual(release_tag_checks(root), [], "only a CI tag run checks the tags on HEAD")
            self.assertEqual(release_tag_checks(root, "v0.8.0"), wanted("v0.8.0", "0.7.0"))
            self.assertEqual(sorted(release_tag_checks(root, "v0.8.0", head_tags=True)),
                             sorted([*on_head, *wanted("v0.8.0", "0.7.0")]))
            # The bump to the patch that fixes v0.7.2, written and staged on its HEAD but not committed:
            # the tag about to be created, which git tag puts on HEAD, does not see it. Locally the
            # wrong tag, which stays for good, does not refuse that commit; CI's tag run still fails.
            bump("0.7.3", "0.7.0", "0.6.0")
            run("add", "CHANGELOG.md", "bin")
            self.assertEqual(release(root), "0.7.3")
            self.assertEqual(release_tag_checks(root), [])
            self.assertEqual([check for check in release_tag_checks(root, head_tags=True) if check[0] != "v" + check[2]],
                             [("v0.7.2", "HEAD:CHANGELOG.md", "0.7.0")])
            self.assertEqual(release_tag_checks(root, "v0.7.3"), wanted("v0.7.3", "0.7.0"))
            # A pre-commit hook inherits GIT_DIR, GIT_INDEX_FILE and friends from the outer commit.
            outer = {"GIT_DIR": str(Path(base, "outer.git")), "GIT_INDEX_FILE": str(Path(base, "outer.index")),
                     "GIT_WORK_TREE": base}
            with patch.dict(os.environ, outer):
                self.assertEqual(sorted(release_tag_checks(root, "v0.7.3", head_tags=True)),
                                 sorted([*on_head, *wanted("v0.7.3", "0.7.0")]))
            # Once committed, HEAD is no longer the tagged commit, and it names the new release.
            run("commit", "-q", "-m", "bump")
            self.assertEqual(release_tag_checks(root, head_tags=True), [])
            self.assertEqual(release_tag_checks(root, "v0.7.3", head_tags=True), wanted("v0.7.3", "0.7.3"))
            # Work-tree edits after that commit do not count either.
            bump("0.7.4", "0.7.3", "0.7.0", "0.6.0")
            self.assertEqual(release_tag_checks(root, "v0.7.3"), wanted("v0.7.3", "0.7.3"))
            # Each committed launcher counts on its own, as when a commit skipped the release-version hook.
            write(root / "bin/claude-as", "#!/bin/sh\n_claude_as_version=0.7.0\n", 0o755)
            run("commit", "-q", "-m", "stale literal", "bin/claude-as")
            self.assertEqual(release_tag_checks(root, "v0.7.3"),
                             wanted("v0.7.3", "0.7.3", {"codex-as": "0.7.3", "claude-as": "0.7.0"}))
            # A committed launcher with no literal, or two, names no release.
            for text in ("#!/bin/sh\n", "#!/bin/sh\n_codex_as_version=0.7.3\n_codex_as_version=0.7.3\n"):
                write(root / "bin/codex-as", text, 0o755)
                run("commit", "-q", "-m", "no single literal", "bin/codex-as")
                with self.assertRaisesRegex(AssertionError, "HEAD:bin/codex-as must set _codex_as_version once"):
                    release_tag_checks(root, "v0.7.3")

if __name__ == "__main__":
    unittest.main(verbosity=2)
