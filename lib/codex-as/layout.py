"""Fixed account views over shared Codex state; private credentials stay in secrets.

The root codex_home/auth.json belongs to native clients and is never read or changed.
"""

import base64
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time


# Share only audited user/state paths. Remote plugin and cloud caches are private.
SHARED_DIRS = (
    "sessions", "archived_sessions", "rollout-migrations", "thread-writer-locks",
    "skills", "rules", "agents", "memories", "memories_v2", "themes", "worktrees",
)
SHARED_FILES = ("config.toml", "history.jsonl", "session_index.jsonl")
OPTIONAL_FILES = ("AGENTS.md", "AGENTS.override.md", "hooks.json", "environments.toml", "mcp.json")
ROOT_PATH_KEYS = {
    "model_instructions_file", "model_catalog_json", "experimental_compact_prompt_file",
    "js_repl_node_path", "js_repl_node_module_dirs", "sqlite_home", "log_dir",
}
TLS_PATH_KEYS = {"ca-certificate", "client-certificate", "client-private-key"}
NETWORK_PATH_KEYS = {"certificate", "private_key", "tls_certificate", "tls_private_key", "tls_ca_certificate"}
# The system configuration layers check.config_sources reads too.
SYSTEM_CONFIG = (Path("/etc/codex/config.toml"), Path("/etc/codex/managed_config.toml"))
# The managed layers, which native Codex applies over the command line's -c values and flags.
MANAGED_CONFIG = (Path("/etc/codex/managed_config.toml"), Path("/etc/codex/requirements.toml"))
# The account lease file's size from which a launch that holds the lease alone empties it before it arrives.
LEASE_LIMIT = 4096
# The thread names Codex keeps, one JSON line per name ({"id", "thread_name", "updated_at"}), and the
# largest copy of it that mend_index() reads.
INDEX = "session_index.jsonl"
INDEX_LIMIT = 64 << 20
# How long mend_index() tries Codex's index lock, which Codex itself takes without blocking and retries.
INDEX_WAIT = 10
UUID_TEXT = re.compile(rb"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def write_all(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def index_thread(line):
    """The thread id of a session_index.jsonl line (bytes), or None when it is no index entry."""
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if isinstance(entry, dict) and isinstance(entry.get("id"), str) and isinstance(entry.get("thread_name"), str):
        return entry["id"]
    return None


def validate_paths(guard, value, prefix=()):
    """Fail closed for the audited schema's path fields in shared user config."""
    if isinstance(value, dict):
        for key, item in value.items():
            field = (*prefix, key)
            scope = prefix[2:] if prefix[:1] == ("profiles",) and len(prefix) >= 2 else prefix
            path_field = (
                (not scope and key in ROOT_PATH_KEYS)
                or (scope[:1] == ("agents",) and key == "config_file")
                or (scope[:2] == ("skills", "config") and key == "path")
                or (scope == ("sandbox_workspace_write",) and key == "writable_roots")
                or (scope[:1] == ("otel",) and "tls" in scope and key in TLS_PATH_KEYS)
                or ("network" in scope and key in NETWORK_PATH_KEYS)
            )
            if path_field:
                paths = item if isinstance(item, list) else [item]
                for path in paths:
                    if isinstance(path, str) and not Path(path).is_absolute():
                        guard.fail(f"shared configuration path {'.'.join(field)} must be absolute; configuration was not rewritten.")
            validate_paths(guard, item, field)
    elif isinstance(value, list):
        for item in value:
            validate_paths(guard, item, (*prefix, "[]"))


def shared_sqlite(guard, root, cwd, profile=None):
    result = root
    config = root / "config.toml"
    if config.exists():
        with config.open("rb") as stream:
            data = guard.tomllib.load(stream)
        validate_paths(guard, data)
        result = Path(data.get("sqlite_home", str(root)))
    # A -p profile layers on the user config from the same directory: same path rules.
    layered = root / (profile + ".config.toml") if profile is not None else None
    if layered is not None and layered.exists():
        with layered.open("rb") as stream:
            data = guard.tomllib.load(stream)
        validate_paths(guard, data)
        if "sqlite_home" in data and Path(data["sqlite_home"]) != result:
            guard.fail("the selected profile conflicts with shared SQLite storage; no launch performed.")
    inherited = os.environ.get("CODEX_SQLITE_HOME")
    if inherited and Path(os.path.abspath(inherited)) != result:
        guard.fail("CODEX_SQLITE_HOME conflicts with shared SQLite storage (value hidden).")
    for path in guard.project_layers(cwd):
        if path.exists() and path != config:
            with path.open("rb") as stream:
                data = guard.tomllib.load(stream)
            if "sqlite_home" in data and Path(data["sqlite_home"]) != result:
                guard.fail(f"{path}: project configuration conflicts with shared SQLite storage; no launch performed.")
    return result


def profile_files(root, home, profile):
    """The selected profile's files: the shared ROOT/PROFILE.config.toml, which a launch links into the
    account HOME, and the account home's own, which native -p loads ($CODEX_HOME/PROFILE.config.toml)
    when it is not a link to the shared one."""
    if profile is None:
        return []
    shared = root / (profile + ".config.toml")
    own = None if home is None else home / shared.name
    if own is None or not os.path.lexists(own) or os.path.realpath(own) == os.path.realpath(shared):
        return [shared]
    return [shared, own]


def hooks_off(guard, root, cwd, profile=None, home=None):
    """The first configuration file native Codex may load for this launch that turns its hooks off,
    or None: the shared config.toml, the selected profile's (profile_files: the account HOME's own
    too), a system or managed one (requirements.toml too, whose [features] pins a feature), or a
    project's (check.project_layers: a lexical or resolved parent of CWD). A project's file counts
    whatever Codex's trust of that project, which is not read (fail closed). Not read: cloud
    requirements, which only Codex fetches, and a requirement that allows managed hooks only, whose
    key in requirements.toml no measurement here has pinned. Under either Codex runs none of the
    guard's hooks; the check after the run tells it from the sessions it takes as the run's
    (launch.run_threads), with the notice where they may be another client's."""
    paths = {root / "config.toml", *SYSTEM_CONFIG, *MANAGED_CONFIG, *profile_files(root, home, profile),
             *guard.project_layers(cwd)}
    for path in sorted(paths):
        if path.exists():
            with path.open("rb") as stream:
                if guard.disables_hooks(guard.tomllib.load(stream)):
                    return path
    return None


def hook_off(guard, root, keys, profile=None, home=None):
    """The first of the shared config.toml and the selected profile's files (profile_files) whose
    [hooks.state] entry for one of KEYS sets enabled to anything but true, or None: native Codex skips
    such a hook, trusted or not. Only enabled is read, never a trust record."""
    paths = [root / "config.toml", *profile_files(root, home, profile)]
    for path in paths:
        if path.exists():
            with path.open("rb") as stream:
                hooks = guard.tomllib.load(stream).get("hooks")
            state = hooks.get("state") if isinstance(hooks, dict) else None
            for key in keys:
                entry = state.get(key) if isinstance(state, dict) else None
                if isinstance(entry, dict) and "enabled" in entry and entry["enabled"] is not True:
                    return path
    return None


def goals_on(guard):
    """The first managed layer that sets goals under [features] to anything but false, or None: it
    would keep goals on over the -c value and the flag that turn them off. The shared, profile,
    project and system config.toml layers lie below the command line. Cloud requirements, which
    only Codex fetches, cannot be read."""
    for path in MANAGED_CONFIG:
        if path.exists():
            with path.open("rb") as stream:
                features = guard.tomllib.load(stream).get("features")
            if isinstance(features, dict) and "goals" in features and features["goals"] is not False:
                return path
    return None


def claims(data):
    """The id_token payload of a ChatGPT login (decoded, never verified)."""
    token = data["tokens"]["id_token"].split(".")[1]
    return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))


def identity(raw):
    data = json.loads(raw)
    if data.get("tokens") is None:
        return ("apikey", data.get("OPENAI_API_KEY"))
    payload = claims(data)
    auth = payload.get("https://api.openai.com/auth", {})
    return ("chatgpt", payload.get("sub"), auth.get("chatgpt_user_id"))


def text(value):
    return value if isinstance(value, str) and value else None


def profile(raw):
    """(email, plan) of a login for --info. An API-key login has no email."""
    data = json.loads(raw)
    if data.get("tokens") is None:
        return None, "API key"
    payload = claims(data)
    auth = payload.get("https://api.openai.com/auth") or {}
    named = payload.get("https://api.openai.com/profile") or {}
    email = text(payload.get("email")) or (text(named.get("email")) if isinstance(named, dict) else None)
    return email, text(auth.get("chatgpt_plan_type")) if isinstance(auth, dict) else None


def owner(raw):
    """(ChatGPT user, workspace) as native Codex records a thread's creator, or None."""
    data = json.loads(raw)
    if data.get("tokens") is None:
        return None
    auth = claims(data).get("https://api.openai.com/auth") or {}
    user = text(auth.get("chatgpt_user_id")) or text(auth.get("user_id")) if isinstance(auth, dict) else None
    account = text(data["tokens"].get("account_id"))
    return (user, account) if user and account else None


def same_identity(left, right):
    a, b = identity(left), identity(right)
    if a[0] != b[0]:
        return False
    pairs = [(x, y) for x, y in zip(a[1:], b[1:]) if x and y]
    return bool(pairs) and all(x == y for x, y in pairs)


class Layout:
    def __init__(self, guard, account, config, *, nonblocking=False):
        self.g = guard
        self.nonblocking = nonblocking
        self.name = account
        self.root = config.codex_home
        self.secrets = config.secrets_dir
        self.home = self.root / "accounts" / account
        self.auth = self.home / "auth.json"
        self.target = self.secrets / f"codex-{account}.json"
        self.fd = self.size = None
        self.enrolled = False  # this launch logged the account in: a missing auth link is its to create

    def private_file(self, path):
        return self.g.private_metadata(path)

    def setup_pending(self):
        path = self.root / "accounts/.locks" / f".setup-{self.name}.json"
        if not os.path.lexists(path):
            return False
        data = json.loads(self.private_file(path), object_pairs_hook=self.g.unique_keys)
        if data != {"version": 2, "account": self.name}:
            self.g.fail("unrecognized pending account setup; preserve account files.")
        return True

    def finish_setup(self):
        if self.setup_pending():
            (self.root / "accounts/.locks" / f".setup-{self.name}.json").unlink()

    def root_check(self):
        # Their parents (HOME by default) must not let others swap them. Below a regular file
        # (ENOTDIR) a parent does not exist either.
        for parent in dict.fromkeys((self.root.parent, self.secrets.parent)):
            try:
                self.g.directory(parent)
            except (FileNotFoundError, NotADirectoryError):
                self.g.fail(f"{parent} does not exist; create it, owned by you and not group or other writable.")
        if os.path.lexists(self.root):
            self.g.directory(self.root)
        if os.path.lexists(self.secrets):
            self.g.directory(self.secrets, private=True)

    def lock(self, fd, operation, wait=0):
        """Unattended requests never wait on another client's lease or index repair, and at most WAIT seconds
        for the setup lock, which the accounts of one batch take at the same moment."""
        if not self.nonblocking:
            return fcntl.flock(fd, operation)
        deadline = time.monotonic() + wait
        while True:
            try:
                return fcntl.flock(fd, operation | fcntl.LOCK_NB)
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    self.g.fail(f"{self.name}: account lock is busy.")
            time.sleep(0.01)

    def share(self):
        self.lock(self.fd, fcntl.LOCK_SH)

    def acquire(self):
        """Exclusive when no other client of this account runs, otherwise shared. Sets SIZE to the lease
        file's size (see arrive)."""
        self.root.mkdir(mode=0o700, exist_ok=True)
        for path in (self.root / "accounts", self.root / "accounts/.locks"):
            path.mkdir(mode=0o700, exist_ok=True)
            self.g.directory(path, private=True)
        path = self.root / "accounts/.locks" / f"{self.name}.lock"
        self.fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        info = os.fstat(self.fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            self.g.fail("unsafe account lease; no launch performed.")
        self.size = info.st_size
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            self.share()
            return False

    def arrive(self, alone=False):
        """Counts this launch in the lease file that acquire() opened: appends one byte (atomically on one
        host; the content is never read) and returns the file's size after it. Another size when a later
        acquire() reads it shows that another launch of the account arrived meanwhile, also one that
        started and ended in between, which the lease itself never shows.

        ALONE (acquire() got the lease exclusively, so no run in progress compares sizes) first empties a
        file of LEASE_LIMIT bytes or more, which bounds it. A launch whose conversion to the shared lease
        let this one in meanwhile left the file that long only when it arrived at LEASE_LIMIT bytes or
        more itself, so it still reads another size afterwards unless as many launches arrive again."""
        fcntl.fcntl(self.fd, fcntl.F_SETFL, fcntl.fcntl(self.fd, fcntl.F_GETFL) | os.O_APPEND)
        if alone and self.size >= LEASE_LIMIT:
            os.ftruncate(self.fd, 0)
        os.write(self.fd, b"\n")
        return os.lseek(self.fd, 0, os.SEEK_CUR)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    @contextmanager
    def setup_lock(self):
        path = self.root / "accounts/.locks/.layout.lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                self.g.fail("unsafe shared layout lease; no initialization performed.")
            self.lock(fd, fcntl.LOCK_EX, wait=1)
            yield
        finally:
            os.close(fd)

    def replace_link(self, path, target):
        staged = path.parent / (".codex-as-link-" + secrets.token_hex(12))
        os.symlink(str(target), staged)
        try:
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)

    def replace_bytes(self, path, raw):
        staged = path.parent / (".codex-as-import-" + secrets.token_hex(12))
        self.g.exclusive(staged, raw)
        try:
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)

    def backup(self, raw):
        self.g.exclusive(self.secrets / (".codex-as-backup-" + secrets.token_hex(12)), raw)

    def check_link(self, path, target):
        if (not path.is_symlink() or path.lstat().st_uid != os.getuid()
                or Path(os.readlink(path)) != target):
            self.g.fail(f"managed link {path} is missing/replaced; preserve it and restore the link before launch.")

    def init_home(self):
        marker = self.home / "codex-as.initialized"
        pending = self.setup_pending()
        marked = os.path.lexists(marker)
        if os.path.lexists(self.home):
            self.g.directory(self.home, private=True)
            if not marked and not pending:
                self.g.fail("unmarked account directory already exists; review it before initialization.")
        if marked and self.private_file(marker) != b"codex-as v2\n":
            self.g.fail("unrecognized account initialization marker; preserve account state.")
        if not marked and not pending:
            path = self.root / "accounts/.locks" / f".setup-{self.name}.json"
            self.replace_bytes(path, json.dumps({"version": 2, "account": self.name}).encode() + b"\n")
        self.home.mkdir(mode=0o700, exist_ok=True)
        self.g.directory(self.home, private=True)
        for name in SHARED_DIRS:
            target = self.root / name
            if not os.path.lexists(target):
                target.mkdir(mode=0o700, exist_ok=True)
            if not target.is_dir():
                self.g.fail("shared state directory has an unexpected file type; preserve it.")
            self.add_link(self.home / name, target)
        for name in SHARED_FILES:
            target = self.root / name
            if not os.path.lexists(target):
                try:
                    self.g.exclusive(target, b"")
                except FileExistsError:
                    pass  # A native root client may have just created it.
            if not target.is_file():
                self.g.fail("shared configuration/history has an unexpected file type; preserve it.")
            self.add_link(self.home / name, target)
        for name in OPTIONAL_FILES:
            self.add_link(self.home / name, self.root / name)
        for path in (self.root / ".tmp", self.home / ".tmp"):
            path.mkdir(mode=0o700, exist_ok=True)
            self.g.directory(path)
        target = self.root / ".tmp/rollout-maintenance.lock"
        if not os.path.lexists(target):
            try:
                self.g.exclusive(target, b"")
            except FileExistsError:
                pass
        self.add_link(self.home / ".tmp/rollout-maintenance.lock", target)
        if not os.path.lexists(marker):
            self.replace_bytes(marker, b"codex-as v2\n")

    def link_profile(self, profile):
        """Show codex_home/PROFILE.config.toml in the account home, where native -p reads it."""
        target = self.root / (profile + ".config.toml")
        if os.path.exists(target):
            try:
                self.add_link(self.home / target.name, target)
            except FileExistsError:
                self.check_link(self.home / target.name, target)  # another launch just made it

    def add_link(self, path, target):
        if not os.path.lexists(path):
            os.symlink(str(target), path)
        else:
            self.check_link(path, target)

    def validate(self):
        self.g.directory(self.home, private=True)
        if self.private_file(self.home / "codex-as.initialized") != b"codex-as v2\n":
            self.g.fail("unrecognized account initialization marker.")
        self.check_link(self.auth, self.target)
        if not os.path.islink(self.home / INDEX) and os.path.isfile(self.home / INDEX):
            self.g.fail(f"Codex replaced the account {INDEX} link with a copy of its own, as it does when it deletes a "
                        f"session; the account's last client to exit restores it, or the next codex-as {self.name} "
                        f"while no client of the account runs.")
        for name in (*SHARED_DIRS, *SHARED_FILES, *OPTIONAL_FILES):
            self.check_link(self.home / name, self.root / name)
        self.check_link(self.home / ".tmp/rollout-maintenance.lock", self.root / ".tmp/rollout-maintenance.lock")
        return self.g.credential(self.target)

    def repair(self, baseline=None):
        if self.auth.is_symlink():
            self.check_link(self.auth, self.target)
            return
        if not os.path.lexists(self.auth):
            self.g.fail(f"account auth.json is absent. A logout inside Codex removes it and revokes the tokens in "
                        f"{self.target}: move that file aside under a name that does not match codex-NAME.json and "
                        f"run codex-as {self.name} to log in again. Otherwise, while the account is idle, run: "
                        f"ln -s {self.target} {self.auth}")
        latest = self.g.credential(self.auth)
        canonical = self.g.credential(self.target)
        if latest != canonical:
            if baseline is None or canonical != baseline or not same_identity(latest, baseline):
                self.g.fail(f"account auth.json and secrets diverged; both kept. While the account is idle, back up "
                            f"both, keep the wanted copy at {self.target}, then run: ln -sfn {self.target} {self.auth}")
            self.backup(latest)
            self.backup(canonical)
            if self.g.credential(self.auth) != latest or self.g.credential(self.target) != canonical:
                self.g.fail("credentials changed during repair; backups preserved.")
            self.replace_bytes(self.target, latest)
        if self.g.credential(self.auth) != latest:
            self.g.fail("account authentication changed during repair; preserve it.")
        self.replace_link(self.auth, self.target)

    @contextmanager
    def index_lock(self, directory):
        """Codex's own lock of DIRECTORY/session_index.jsonl, an flock of its .lock file, held exclusively."""
        path = directory / (INDEX + ".lock")
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                self.g.fail(f"{path} is not a regular file; preserve it.")
            deadline = time.monotonic() + INDEX_WAIT
            while True:
                try:
                    self.lock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        self.g.fail(f"{path} stayed locked; the session index link is restored by the next launch.")
                    time.sleep(0.05)
            yield
        finally:
            os.close(fd)

    def index_bytes(self, path):
        """The bytes of an index copy: a regular file of this user's, at most INDEX_LIMIT bytes."""
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > INDEX_LIMIT:
                self.g.fail(f"{path} is not a session index of yours (a regular file of at most {INDEX_LIMIT} bytes); "
                            f"preserve it and restore the link before launch.")
            raw = b""
            while chunk := os.read(fd, 1 << 20):
                raw += chunk
            return raw, stat.S_IMODE(info.st_mode)
        finally:
            os.close(fd)

    def rollout_threads(self):
        """The thread ids that a rollout file name under the shared sessions or archived_sessions holds. A folder
        it cannot read raises: a rollout missed there would make its session's name look deleted."""
        def unread(error):
            raise error

        found = set()
        for name in ("sessions", "archived_sessions"):
            for _, _, files in os.walk(self.root / name, onerror=unread):
                for file in files:
                    found.update(match.decode() for match in UUID_TEXT.findall(file.encode()))
        return found

    def mend_index(self):
        """Restores the account's link to the shared session index after Codex replaced it. Codex rewrites
        CODEX_HOME/session_index.jsonl by renaming a new file over it when it deletes a session (codex delete,
        /delete, thread/delete; measured with codex-cli 0.174.0), so in the account home the link becomes a
        filtered copy of the account's own. Run while no other client of the account runs: under Codex's
        index locks of both homes, the copy's lines that the shared index lacks join it, the shared index's
        lines of the threads that the copy lacks and no rollout holds any more (the sessions deleted) leave
        it, and the link is restored. Returns whether it mended. A copy with a line of its own that is no
        index line is left to its owner (validate() refuses the launch)."""
        path, shared = self.home / INDEX, self.root / INDEX
        try:
            if not (os.path.lexists(self.home / "codex-as.initialized") and stat.S_ISREG(path.lstat().st_mode)):
                return False
        except FileNotFoundError:
            return False
        self.g.directory(self.home, private=True)
        with self.index_lock(self.home), self.index_lock(self.root):
            own, _ = self.index_bytes(path)
            own = [line for line in own.split(b"\n") if line]
            raw, mode = self.index_bytes(shared)
            theirs = [line for line in raw.split(b"\n") if line]
            present = set(theirs)
            # Codex copies a shared line that it cannot read (a torn one, say) as it stands.
            if any(index_thread(line) is None for line in own if line not in present):
                self.g.fail(f"managed link {path} was replaced by a file that is not a Codex session index; "
                            f"preserve it and restore the link before launch.")
            added = list(dict.fromkeys(line for line in own if line not in present))
            gone = {index_thread(line) for line in theirs} - {index_thread(line) for line in own} - {None}
            if gone:
                gone -= self.rollout_threads()
            if gone:
                staged = self.root / (".codex-as-index-" + secrets.token_hex(12))
                kept = [line for line in theirs if index_thread(line) not in gone]
                fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
                try:
                    try:
                        write_all(fd, b"".join(line + b"\n" for line in kept + added))
                        os.fchmod(fd, mode)
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                    os.replace(staged, shared)
                finally:
                    staged.unlink(missing_ok=True)
            elif added:
                fd = os.open(shared, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC)
                try:
                    write_all(fd, (b"\n" if raw and not raw.endswith(b"\n") else b"")
                              + b"".join(line + b"\n" for line in added))
                finally:
                    os.close(fd)
            self.replace_link(path, shared)
        return True

    def prepare(self):
        """Initializes or checks the account home of a launch that is the account's only client. Returns
        whether it restored the session index link (mend_index)."""
        with self.setup_lock():
            mended = self.mend_index()
            self.init_home()
            if not os.path.lexists(self.auth) and (self.enrolled or self.setup_pending()):
                self.add_link(self.auth, self.target)
            else:
                self.repair()
            self.validate()
            self.finish_setup()
        return mended
