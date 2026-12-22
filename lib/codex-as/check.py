"""Small stdlib guard for the executable shell command; never rewrites JSON."""

import base64
from dataclasses import dataclass
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
import tomllib
import uuid


def styled(text, style, fd):
    """CODING_AGENT_KIT_COLOR=auto|always|never per destination; NO_COLOR or TERM=dumb turn it off."""
    mode = os.environ.get("CODING_AGENT_KIT_COLOR", "auto")
    enabled = (not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
               and (mode == "always" or (mode != "never" and os.isatty(fd))))
    return f"\033[{style}m{text}\033[0m" if enabled and text.strip() else text


def fail(message):
    raise ValueError(message)


# Oldest release with the shared thread writer locks the account homes rely on.
MINIMUM_VERSION = (0, 161, 0)


def codex_version(text, *, stable_only=False):
    """Accept any release from the minimum on; behavior is checked at runtime."""
    match = re.fullmatch(r"codex-cli (\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.-]+)?", text.strip())
    if not match:
        fail("unrecognized Codex version output; no launch performed.")
    version = tuple(int(part) for part in match.groups()[:3])
    # A prerelease precedes its release, so 0.161.0-alpha is below the minimum.
    if (*version, match[4] is None) < (*MINIMUM_VERSION, True):
        fail("Codex version %d.%d.%d or newer is required; found %s." % (*MINIMUM_VERSION, text.strip()))
    return None if stable_only and match[4] else version


def link_target(path):
    """Follow one link without resolving the installer's replaceable current link."""
    return Path(os.path.abspath(path.parent / path.readlink())) if path.is_symlink() else path


def update_source(config, codex):
    """Only offer releases for an installation the shared 'codex update' can target."""
    command = Path(codex)
    if not command.is_absolute() or any(name in os.environ for name in (
            "CODEX_MANAGED_BY_NPM", "CODEX_MANAGED_BY_BUN", "CODEX_MANAGED_BY_PNPM", "CODEX_MANAGED_BY_VITE_PLUS")):
        return None
    exe = command.resolve()
    standalone = config.codex_home.resolve() / "packages/standalone"
    if exe.is_relative_to(standalone / "releases"):
        # The installer switches the visible command and the shared current link.
        # Respect pinned versions, daemon-only installs and alternate commands.
        directory = Path(os.environ.get("CODEX_INSTALL_DIR") or config.home / ".local/bin")
        visible = directory / "codex"
        # The installer's links keep the caller's spelling of the home, which may lie below a linked directory.
        targets = {home / "packages/standalone/current" / name for home in (config.codex_home, config.codex_home.resolve())
                   for name in ("bin/codex", "codex")}
        if (directory.is_absolute() and link_target(visible) in targets and visible.resolve() == exe
                and (command in targets or link_target(command) in targets | {visible})
                and os.environ.get("CODEX_RELEASE", "") in ("", "latest")
                and not any(os.environ.get(key) == "1" for key in (
                    "CODEX_INSTALL_DAEMON_ONLY", "CODEX_INSTALL_DEFER_SELECTION",
                    "CODEX_INSTALL_IF_LATEST", "CODEX_INSTALL_IF_CURRENT"))):
            return "standalone"
        return None
    # Native Codex finds the package manager on PATH. An explicit Codex
    # path may select a different Node or Homebrew installation.
    if command.parts[-2:] != ("bin", "codex"):
        return None
    prefix = command.parent.parent
    if (exe == prefix.resolve() / "lib/node_modules/@openai/codex/bin/codex.js"
            and all(shutil.which(name) == str(command.parent / name) for name in ("npm", "node"))
            and all(Path(value) == prefix for key, value in os.environ.items() if key.lower() == "npm_config_prefix")
            and "bun" not in os.environ.get("npm_execpath", "")
            and "bun/" not in os.environ.get("npm_config_user_agent", "")):
        return "npm"
    if (sys.platform == "darwin" and prefix in (Path("/opt/homebrew"), Path("/usr/local"))
            and exe.is_relative_to(prefix / "Caskroom/codex") and shutil.which("brew") == str(command.parent / "brew")):
        return "brew"
    return None


# Native Codex 0.161-0.163 options that take a value (root, resume, fork, exec, review).
VALUES = {
    "-c", "--config", "-m", "--model", "-i", "--image", "-C", "--cd", "-p", "--profile",
    "-s", "--sandbox", "-a", "--ask-for-approval", "--add-dir", "--enable",
    "--disable", "--output-schema", "--color", "-o", "--output-last-message",
    "--thread-source", "--cyber-access-program", "--base", "--commit", "--title", "--listen",
}
# And those of sandbox alone, before its command line.
SANDBOX_VALUES = {"-P", "--permission-profile", "--permissions-profile", "--sandbox-state-json",
                  "--sandbox-state-readable-root", "--allow-unix-socket"}
SWITCHES = {
    "--strict-config", "--approve-for-me", "--dangerously-bypass-approvals-and-sandbox",
    "--dangerously-bypass-hook-trust", "--worktree", "--search", "--no-alt-screen",
    "--no-daemon", "-h", "--help", "-V", "--version", "--json", "--last",
    "--all", "--include-non-interactive", "--skip-git-repo-check", "--ephemeral",
    "--ignore-user-config", "--ignore-rules", "--uncommitted", "--yolo", "--not-so-yolo",
    "--experimental-json",
}
# Remote backends and local providers bypass the account login.
REFUSED = {"--remote", "--remote-auth-token-env", "--oss", "--local-provider"}
# Native `app` is a subcommand only where the Desktop app exists; elsewhere it is a prompt.
DESKTOP = sys.platform in {"darwin", "win32"}
EXEC = {"exec", "exec-prompt", "exec-resume"}
# Root subcommands and aliases of native Codex 0.163.0 and 0.169.0, hidden ones included, plus clap's help.
# git-credential (hidden, from 0.169.0) with an OPERATION is a plain form, refused in no launch, whatever the
# OPERATION: run_git_credential in codex-rs/cli/src/git_credential.rs (the same at rust-v0.169.0 and
# rust-v0.171.0-alpha.12) reads Git's request and returns for store and erase ("Git approval/rejection
# never stores another copy or changes the Codex login"), so, unlike logout, neither removes, replaces
# or writes auth.json, the keyring or a credential store. Codex 0.161.0 to 0.168 take git-credential as their
# root prompt: clap runs the TUI with it, or drops it for a subcommand after it (git-credential exec go runs
# exec), and refuses any other word after it but help, its help subcommand. So with a reserve git-credential
# is refused unless its first word is an OPERATION (which Git always passes) or help.
COMMANDS = {
    "agents", "tcp-tunnel", "exec", "e", "review", "login", "git-credential", "logout", "mcp", "plugin",
    "app-server", "remote-control", "app", "completion", "update", "doctor", "sandbox",
    "debug", "execpolicy", "apply", "a", "resume", "queue", "archive", "delete",
    "migrate-rollouts", "migrate-nfs-db", "unarchive", "fork", "cloud", "cloud-tasks",
    "responses-api-proxy", "stdio-to-uds", "exec-server", "features", "help",
}
# git-credential's OPERATION values (codex-rs/cli/src/git_credential.rs, 0.169.0).
OPERATIONS = {"get", "store", "erase", "capability"}
# The launcher sets these. Only the shared home can run the native updater.
FIXED_KEYS = {"cli_auth_credentials_store", "sqlite_home", "check_for_update_on_startup"}
# Replaces the ChatGPT login with an agent identity.
FEATURES = {"use_agent_identity"}
# The feature that runs hooks, and its legacy name.
HOOK_FEATURES = ("hooks", "codex_hooks")
# Launch forms with a usage reserve on: the guard's hooks see the model work of a session
# (interactive) or of a run (headless); the refused ones run model work they cannot see or stop.
INTERACTIVE = {None, "resume", "fork"}
HEADLESS = {*EXEC, "review"}
UNGUARDED = {"cloud", "app-server", "exec-server", "remote-control"}
# app-server's schema generators (codex-rs/cli/src/main.rs, AppServerSubcommand, 0.169.0) write protocol
# bindings and start no app server, so they are plain as the first word after app-server.
SCHEMAS = {"generate-ts", "generate-json-schema", "generate-internal-json-schema"}
PROFILE = re.compile(r"[A-Za-z0-9_-]+")  # native ProfileV2Name
# uuid::Uuid::parse_str forms; anything else is a session name to native Codex.
HYPHENATED = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
SESSION_ID = re.compile(rf"(?:urn:uuid:)?{HYPHENATED}|\{{{HYPHENATED}\}}|[0-9a-fA-F]{{32}}")


@dataclass(frozen=True)
class Plan:
    mode: str  # "interactive" or "exec"
    cwd: Path
    command: str | None  # first root subcommand, "exec-resume", or None for the TUI
    resume_id: str | None  # interactive resume UUID to take over
    recover_id: str | None  # fork/exec resume UUID: only finish an interrupted takeover
    scope: object  # picker/--last: None, "all", or the directory whose sessions are listed
    last: bool
    include_non_interactive: bool
    no_daemon: bool  # root --no-daemon given; native refuses a second one
    rootless: bool  # root help or version, update and completion need no account
    unknown: tuple  # options this scan does not know (typos fail in clap after any takeover)
    profile: str | None  # -p/--profile: layers codex_home/NAME.config.toml
    forked: bool = False  # fork or exec fork: recover_id is the source, not a thread this run writes
    query: bool = False  # -h, --help, -V, --version or help: native prints and runs nothing
    # With a usage reserve on: "interactive" or "headless" get the guard's hooks, "refused" is
    # refused, "plain" (no model work, or help and version) launches as without reserves.
    form: str = "plain"
    hooks_override: bool = False  # a -c/--config value under hooks, which the guard's own would meet
    hooks_disabled: bool = False  # --disable hooks, or a -c value that turns the hooks feature off
    goals_on: bool = False  # --enable goals, or a -c value that could turn goals on over the launcher's goals off
    ephemeral: bool = False  # --ephemeral: no rollout for the guard to read
    ignore_user_config: bool = False  # --ignore-user-config: no hook trust records
    worktree: bool = False  # --worktree: the session runs in a Git worktree Codex manages, not in cwd
    everywhere: bool = False  # exec resume --all: --last continues a session of any directory
    offer_update: bool = False  # an interactive start without an initial prompt

    @property
    def continued(self):
        """The threads this run appends to, an interactive or exec resume; a fork writes a new one."""
        return tuple(thread for thread in (self.resume_id, None if self.forked else self.recover_id) if thread)


def session_id(text):
    return str(uuid.UUID(text)) if isinstance(text, str) and SESSION_ID.fullmatch(text) else None


def toml_value(raw):
    # Native -c parses the value as TOML, else keeps the unquoted text.
    try:
        return tomllib.loads("_x_ = " + raw)["_x_"]
    except tomllib.TOMLDecodeError:
        # Native parses TOML 1.1 (trailing commas, newlines in inline tables); a table or
        # array this parser cannot read could hide a key, so it is not taken as text.
        if raw.strip()[:1] in ("{", "["):
            fail("a -c table or array uses TOML this Python cannot check; write it as TOML 1.0.")
        return raw.strip().strip("\"'")


def settings(cfg, project=False):
    """Fail on settings that select another login, provider, endpoint or credential store.

    Native drops the provider and endpoint keys from project config, which comes from
    repository contents, so a project layer is checked only for the others."""
    if not isinstance(cfg, dict):
        return
    if not project:
        if cfg.get("model_provider", "openai") != "openai":
            fail("a configuration selects another model provider; review its auth/billing source first.")
        providers = cfg.get("model_providers")
        provider = providers.get("openai") if isinstance(providers, dict) else None
        if isinstance(provider, dict) and any(k in provider for k in (
                "env_key", "experimental_bearer_token", "base_url", "http_headers", "env_http_headers",
                "requires_openai_auth", "auth", "gateway_oauth", "aws")):
            fail("configuration overrides OpenAI provider authentication/endpoint; review it first.")
        if cfg.get("chatgpt_base_url") or cfg.get("openai_base_url"):
            fail("configuration overrides ChatGPT authentication endpoint; review it first.")
    if cfg.get("forced_login_method") or cfg.get("forced_chatgpt_workspace_id"):
        fail("local login/workspace restrictions require credential review; no switch performed and no policy removed.")
    features = cfg.get("features")
    if isinstance(features, dict) and any(features.get(name) not in (None, False) for name in FEATURES):
        fail("an authentication feature (" + ", ".join(sorted(FEATURES)) + ") is enabled; it replaces the account login.")


def disables_hooks(cfg):
    """Whether a configuration layer (or one -c value) turns the hooks feature off: [features]
    names it with a value other than true, which native Codex refuses unless it is false."""
    features = cfg.get("features") if isinstance(cfg, dict) else None
    return isinstance(features, dict) and any(name in features and features[name] is not True
                                              for name in HOOK_FEATURES)


def enables_goals(parts, cfg):
    """Whether one -c value (its dotted key PARTS and the configuration CFG it sets) could turn goals on
    over the launcher's own -c features.goals=false: it sets features.goals to anything but false, or
    replaces the whole features table with one that does not set it false. Native Codex applies a
    -c value by replacing what its key names."""
    features = cfg.get("features")
    if parts == ["features"]:
        return not (isinstance(features, dict) and features.get("goals") is False)
    return isinstance(features, dict) and "goals" in features and features["goals"] is not False


def dotted(text):
    """The key of one -c KEY=VALUE as native Codex splits it."""
    parts = [part.strip().strip("\"'") for part in text.partition("=")[0].strip().split(".")]
    return ["features", "use_legacy_landlock"] if parts == ["use_legacy_landlock"] else parts


def override(text):
    """Check one -c KEY=VALUE the way native Codex applies it: dotted key, TOML value. Returns
    the configuration it sets, as a nested table."""
    raw = text.partition("=")[2]
    parts = dotted(text)
    if parts[0] in FIXED_KEYS:
        fail("authentication/provider configuration overrides are refused.")
    nested = cfg = {}
    for part in parts[:-1]:
        nested = nested.setdefault(part, {})
    nested[parts[-1]] = toml_value(raw)
    settings(cfg)
    return cfg


def arguments(args, config):
    # A bounded scan, not a replacement for clap: arguments are forwarded
    # unchanged. Values and prompts are never read as subcommands once a
    # subcommand is known. A root PROMPT does not end clap's subcommand
    # recognition, so words are checked until a subcommand or --. Unknown
    # options are forwarded as switches, so their values are scanned as words.
    mode, root, cwd = "interactive", True, Path.cwd()
    command, target, last, query, show_all, everywhere = None, None, False, False, False, False
    no_daemon, others, words, unknown, bare, profile, forked = False, False, [], [], False, None, False
    hooks_override = hooks_disabled = goals_on = ephemeral = ignore_user_config = worktree = schema = False
    has_prompt = False
    known = 0  # how many unknown options came before the subcommand
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--":
            if command in {"resume", "fork", "exec-resume"} and target is None and i < len(args):
                target = args[i]
                i += 1
            has_prompt |= any(args[i:])
            if command == "git-credential" and i < len(args):
                words.append(args[i])  # its OPERATION from 0.169.0; before, clap refuses any word here
            break
        if arg.startswith("--"):
            flag, sep, value = arg.partition("=")
        elif len(arg) > 2 and arg[0] == "-" and (arg[:2] in VALUES or arg[:2] == "-p"):
            # clap's attached short values: -C/dir, -C=/dir, -cmodel=x.
            flag, sep, value = arg[:2], "=", arg[2:].removeprefix("=")
        else:
            flag, sep, value = arg, "", ""
        if flag in REFUSED:
            fail("unsupported option; remote/provider/auth overrides are refused.")
        if flag == "--startup-sign-out" and command == "app-server":
            # Removes auth.json and revokes the tokens (codex-cli 0.169.0). clap takes it only before app-server's
            # subcommand, but a word before it may be the value of an option this scan does not know.
            fail("unsupported option; app-server --startup-sign-out signs the account out and revokes its tokens, "
                 "as logout does.")
        if flag in VALUES or command == "sandbox" and flag in SANDBOX_VALUES:
            if not sep:
                if i == len(args):
                    fail("option requires a value; no account switch performed.")
                value = args[i]
                i += 1
                # A spaced -i/--image takes every following non-option word (`<FILE>...`), exec's too, so a
                # help, resume or fork word after it is an image; exec resume's and exec fork's take one.
                while (flag in {"-i", "--image"} and command != "exec-resume" and i < len(args)
                       and not args[i].startswith("-")):
                    i += 1
        elif flag in SWITCHES:
            last |= flag == "--last"
            show_all |= flag == "--all" and command == "resume"
            everywhere |= flag == "--all" and command == "exec-resume"
            others |= flag == "--include-non-interactive"
            no_daemon |= flag == "--no-daemon" and root
            ephemeral |= flag == "--ephemeral"
            ignore_user_config |= flag == "--ignore-user-config"
            worktree |= flag == "--worktree"
            query |= flag in {"-h", "--help", "-V", "--version"}
            # Only root help or version is the same for every login; elsewhere -h may be a command's.
            bare |= flag in {"-h", "--help", "-V", "--version"} and root and not words
            continue
        elif arg.startswith("-") and arg != "-":
            unknown.append(flag)
            continue
        else:
            if root and (arg not in COMMANDS or (arg == "app" and not DESKTOP)):
                words.append(arg)  # a root prompt
                has_prompt |= bool(arg)
            if root:
                if arg in {"login", "logout"} and not harmless(arg, args[i:]):
                    fail("unsupported subcommand; login and logout revoke the account's tokens "
                         "(a missing account logs in on its first codex-as NAME).")
                if arg in {"agents", "queue"} or (arg == "app" and DESKTOP):
                    # Each needs or starts a daemon in the account home, which would hold its lease.
                    fail(f"codex {arg} needs the shared Codex daemon; codex-as accounts run without one.")
                if arg == "help":
                    query = bare = True  # help never runs the subcommand it describes
                    break
                if arg in COMMANDS and (arg != "app" or DESKTOP):
                    root, words, known = False, [], len(unknown)
                    command = {"e": "exec", "a": "apply", "cloud-tasks": "cloud"}.get(arg, arg)
                    if command == "exec":
                        mode = "exec"
            elif command == "exec":
                if arg == "help":
                    query = True  # exec has subcommands, so clap reads this word as its help subcommand
                    break
                command = "exec-resume" if arg in {"resume", "fork"} else "exec-prompt"
                forked = arg == "fork"
            elif command == "sandbox":
                break  # the rest is the sandboxed command line
            elif command in {"resume", "fork", "exec-resume"} and target is None:
                target = arg
            else:
                words.append(arg)
                if command in {"resume", "fork"}:
                    has_prompt |= bool(arg)
                # An option this scan does not know may have taken the word as its value (--cloud-skills-snapshot).
                schema |= command == "app-server" and words == [arg] and arg in SCHEMAS and len(unknown) == known
                if words == ["help"] and command in UNGUARDED - {"remote-control"} or (
                        command == "debug" and words == ["app-server", "help"]):
                    query = True  # these have subcommands too, so clap reads this word as their help subcommand
                    break
                # Foreground remote-control and stdio app-server need no daemon; these manage one. After a schema
                # generator, daemon is the generator's word (--out daemon).
                if command == "remote-control" or (command == "app-server" and "daemon" in words and not schema):
                    fail("this command manages a Codex daemon; codex-as accounts run without one.")
                if command == "features" and words[:1] == ["enable"] and arg in FEATURES:
                    fail("an authentication feature replaces the account login; it is refused.")
            continue
        if flag in {"-c", "--config"}:
            cfg = override(value)
            hooks_override |= "hooks" in cfg
            hooks_disabled |= disables_hooks(cfg)
            goals_on |= enables_goals(dotted(value), cfg)
        elif flag in {"-C", "--cd"}:
            cwd = config.expand(value).absolute()
        elif flag in {"-p", "--profile"}:
            profile = value
        elif flag == "--enable" and value.strip() in FEATURES:
            fail("an authentication feature replaces the account login; it is refused.")
        elif flag == "--enable":
            goals_on |= value.strip() == "goals"
        elif flag == "--disable":
            hooks_disabled |= value.strip() in HOOK_FEATURES
    rootless = bare or command in {"update", "completion"}
    if query or rootless:
        form = "plain"
    elif command in UNGUARDED and not schema or (command == "debug" and words[:1] == ["app-server"]) or (
            command == "git-credential" and not (words and words[0] in {*OPERATIONS, "help"})):
        # debug app-server send-message-v2 runs a turn through an app server; git-credential with no OPERATION as its
        # first word is a prompt to Codex 0.161.0 to 0.168 (from 0.169.0 clap requires one and runs nothing else).
        form = "refused"
    else:
        form = "interactive" if command in INTERACTIVE else "headless" if command in HEADLESS else "plain"
    if "--cloud" in unknown and not query and command in INTERACTIVE | EXEC:
        # Codex would refuse it for the sqlite_home that the launcher adds, a setting the caller never gave.
        fail("unsupported option; Codex does not take --cloud with the shared SQLite home that codex-as sets.")
    exact = target is not None and not last and not query
    if exact and not unknown and session_id(target) is None:
        fail("resume/fork requires a session UUID; use --last or the native picker instead of a session name.")
    target_id = session_id(target) if exact else None
    resume_id = target_id if command == "resume" else None
    picking = command == "resume" and resume_id is None and not query
    # The picker and --last list this directory's sessions unless --all.
    scope = None if not picking else "all" if show_all else cwd
    # Like native Codex, never interrupt an initial prompt with an update question.
    # With --last, the first positional after resume or fork is itself the prompt.
    offer_update = form == "interactive" and not (unknown or has_prompt or (last and target) or ignore_user_config)
    return Plan(mode, cwd, command, resume_id, target_id if command in {"fork", "exec-resume"} else None,
                scope, last and picking, others, no_daemon, rootless, tuple(unknown),
                profile if profile is not None and PROFILE.fullmatch(profile) else None,
                forked=forked or command == "fork", query=query, form=form, hooks_override=hooks_override,
                hooks_disabled=hooks_disabled, goals_on=goals_on, ephemeral=ephemeral,
                ignore_user_config=ignore_user_config, worktree=worktree, everywhere=everywhere, offer_update=offer_update)



def harmless(command, rest):
    """login status, or help for login or logout, revokes nothing."""
    j = 0
    while j < len(rest):
        arg = rest[j]
        j += 1
        if arg in {"-h", "--help"}:
            return True
        if arg == "--":
            return False
        if arg in {"-c", "--config", "--enable", "--disable"}:
            j += 1
        elif not arg.startswith("-"):
            return command == "login" and arg == "status"
    return False


_KIT_CONFIG = []


def kit_config():
    """lib/coding-agent-kit/config.py by path, loaded once when first needed: its private_group and
    access_acl are the kit's private-group rule. None when it cannot be loaded (group write then
    counts as other users' write)."""
    if not _KIT_CONFIG:
        lib = Path(os.path.realpath(__file__)).parent.parent
        spec = importlib.util.spec_from_file_location("codex_as_check_config", lib / "coding-agent-kit/config.py")
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except (OSError, ImportError, SyntaxError):
            module = None
        _KIT_CONFIG.append(module)
    return _KIT_CONFIG[0]


def others_can_write(info, path):
    """Whether a user other than this one can write the directory INFO describes (PATH): other write,
    or group write unless the group is the user's private group without an access ACL (config.py's
    rule, as a 002 umask gives on a user-private-group system); an unreadable ACL counts."""
    if info.st_mode & stat.S_IWOTH:
        return True
    if not info.st_mode & stat.S_IWGRP:
        return False
    settings = kit_config()
    try:
        return settings is None or not settings.private_group(info.st_gid) or settings.access_acl(path)
    except OSError:
        return True


def directory(path, private=False):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        fail(f"{path}: must be an owned directory, never a symlink.")
    if others_can_write(info, path):
        fail(f"{path}: directory must not be writable by other users (other write, or group write by a group "
             f"that is not your private group); run chmod go-w {shlex.quote(str(path))}.")
    if private and info.st_mode & 0o777 != 0o700:
        fail(f"{path}: private credential/account directory must have permissions 0700; review it before changing permissions.")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail("credential JSON contains duplicate fields.")
        result[key] = value
    return result


def credential(path):
    # O_NOFOLLOW plus fstat avoids following a swapped symlink and checks the
    # actual opened inode. No chmod, writes, partial copies or token output.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            fail("credential must be an owned regular file with exactly one hard link.")
        if stat.S_IMODE(info.st_mode) != 0o600:
            fail("credential permissions must be 0600; no chmod was performed.")
        raw = stream.read()
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys,
                          parse_constant=lambda _: fail("credential JSON contains a non-finite number."))
    if not isinstance(data, dict):
        fail("credential JSON must be a complete file login object.")
    tokens = data.get("tokens")
    key = data.get("OPENAI_API_KEY")
    if any(data.get(k) is not None for k in ("personal_access_token", "bedrock_api_key", "bedrock_access_keys", "agent_identity")):
        fail("credential contains an alternative authentication source; review it first.")
    nonempty = lambda item: isinstance(item, str) and bool(item.strip())
    chatgpt = (
        isinstance(tokens, dict)
        and all(nonempty(tokens.get(k)) for k in ("id_token", "access_token", "refresh_token", "account_id"))
        # A native browser login may store an API key beside its tokens; auth_mode chatgpt never uses that key.
        and (key is None and data.get("auth_mode") in (None, "chatgpt")
             or nonempty(key) and data.get("auth_mode") == "chatgpt")
    )
    apikey = nonempty(key) and tokens is None and data.get("auth_mode") in (None, "apikey")
    if not (chatgpt or apikey):
        fail("credential has no complete ChatGPT tokens or file API-key login; not server validation.")
    refreshed = data.get("last_refresh")
    if chatgpt or refreshed is not None:
        if not isinstance(refreshed, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", refreshed):
            fail("credential requires a valid last_refresh timestamp.")
        try:
            datetime.fromisoformat(refreshed)
        except ValueError:
            fail("credential requires a valid last_refresh timestamp.")
    if chatgpt:
        try:
            parts = tokens["id_token"].split(".")
            if len(parts) != 3 or not all(parts) or not re.fullmatch(r"[A-Za-z0-9_-]+", parts[1]):
                fail("invalid ID token envelope.")
            payload = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
            if not isinstance(json.loads(payload), dict):
                fail("invalid ID token payload.")
        except (ValueError, UnicodeError):
            fail("ChatGPT timestamp/ID-token structure is invalid; no signature or server validation performed.")
    return raw


def accounts(root):
    """Metadata only: completion must never open credentials or start a CLI."""
    if not os.path.lexists(root):
        return []
    directory(root, private=True)
    names = []
    for path in root.iterdir():
        match = re.fullmatch(r"codex-([A-Za-z0-9_-]+)\.json", path.name)
        if not match:
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue  # the entry disappeared after the directory was read
        if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600):
            names.append(match[1])
    return sorted(names)


class Terminal:
    def __init__(self):
        self.fd = os.open("/dev/tty", os.O_RDWR)

    def fileno(self):
        return self.fd

    def write(self, text, style="36"):
        os.write(self.fd, styled(text, style, self.fd).encode("utf-8"))

    def readline(self):
        line = bytearray()
        while True:
            byte = os.read(self.fd, 1)
            if not byte or byte == b"\n":
                return line.decode("utf-8", errors="replace")
            line.extend(byte)

    def close(self):
        os.close(self.fd)


def terminal(refusal="an interactive controlling terminal is required to confirm a takeover."):
    try:
        return Terminal()
    except OSError:
        fail(refusal)


def confirm(tty, text):
    tty.write(text + " [y/N] ", "33")
    answer = tty.readline()
    if answer.strip().lower() not in ("y", "yes"):
        fail("cancelled; no account switch performed.")


def exclusive(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    inode = os.fstat(fd).st_ino
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        if path.lstat().st_ino == inode:
            path.unlink()
        raise


# The highest directory whose .codex/config.toml counts as a project layer: with /, every parent of the
# working directory, more than native Codex loads (fail closed). The tests set their own directory.
PROJECT_TOP = Path("/")


def denied(path):
    """Whether permissions keep this user from reading PATH."""
    try:
        path.open("rb").close()
    except PermissionError:
        return True
    except OSError:
        pass  # absent, or refused by whoever reads it
    return False


def project_layers(cwd):
    """The .codex/config.toml of every lexical and resolved parent of CWD (a symlinked -C has both) at or
    below PROJECT_TOP: each file native Codex may load as a project layer. One that permissions deny this user,
    as in another user's private .codex, is left out: Codex cannot load it either, and stops itself if it tries."""
    top = PROJECT_TOP
    layers = {parent / ".codex/config.toml" for place in (cwd, cwd.resolve()) for parent in (place, *place.parents)
              if parent == top or top in parent.parents}
    return {path for path in layers if not denied(path)}


def config_sources(root, cwd, profiles):
    """Validate the layers and honor a startup update opt-out in any of them."""
    check_updates = True
    user = {root / "config.toml", Path("/etc/codex/config.toml"), Path("/etc/codex/managed_config.toml"),
            Path("/etc/codex/requirements.toml"), *profiles}
    project = project_layers(cwd)
    for path in sorted(user | project):
        try:
            if not path.exists():
                continue
            with path.open("rb") as stream:
                cfg = tomllib.load(stream)
            settings(cfg, project=path not in user)
            if path.name in {"requirements.toml", "managed_config.toml"} and cfg.get("cli_auth_credentials_store", "file") != "file":
                fail("administrator credential-store policy conflicts with file authentication; no switch performed.")
        except tomllib.TOMLDecodeError as error:
            fail(f"{path}: TOML this Python cannot check ({error}); no launch performed.")
        except UnicodeDecodeError:
            fail(f"{path}: not UTF-8; no launch performed.")
        except OSError as error:
            fail(f"{path}: {error.strerror}; no launch performed.")
        except ValueError as error:
            fail(f"{path}: {error}")
        if cfg.get("check_for_update_on_startup", True) is not True:
            check_updates = False
    # Codex still loads/enforces its own system, workspace and cloud policies.
    return check_updates


def preflight(account, plan, config, profiles):
    expected = config.codex_home
    allowed = (expected, expected / "accounts" / account)
    if "CODEX_HOME" in os.environ:
        inherited = Path(os.path.abspath(os.environ["CODEX_HOME"]))
        if inherited not in allowed:
            if inherited.parent != expected / "accounts" or not re.fullmatch(r"[A-Za-z0-9_-]+", inherited.name):
                fail("CODEX_HOME conflicts with the shared root/managed accounts; no launch performed.")
            directory(inherited.parent, private=True)
            directory(inherited, private=True)
            if private_metadata(inherited / "codex-as.initialized") != b"codex-as v2\n":
                fail("inherited account home is not initialized by codex-as.")
    # Variables that native Codex 0.161-0.163 reads as a login, token endpoint or billing scope.
    names = (
        "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_API_KEY",
        "OPENAI_IDENTITY_TOKEN_FILE", "OPENAI_ORGANIZATION", "OPENAI_PROJECT",
        "OPENAI_FEDERATION_RULE_ID", "OPENAI_WORKLOAD_IDENTITY_CONTEXT",
        "CODEX_REFRESH_TOKEN_URL_OVERRIDE", "CODEX_REVOKE_TOKEN_URL_OVERRIDE",
        "CODEX_APP_SERVER_LOGIN_CLIENT_ID", "CODEX_APP_SERVER_LOGIN_ISSUER",
        "CODEX_AUTHAPI_BASE_URL", "CODEX_AGENT_IDENTITY_AUTHAPI_BASE_URL",
        "CODEX_AGENT_IDENTITY_JWKS_BASE_URL",
    )
    conflicts = [name for name in names if name in os.environ]
    if conflicts:
        fail("authentication/endpoint environment conflict: " + ", ".join(conflicts) + " (values hidden).")
    return config_sources(expected, plan.cwd, profiles)


def private_metadata(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            fail("unsafe layout/lease metadata; no repair performed.")
        return stream.read()


def emit(text):
    """TEXT and a newline on stderr. A stderr that is gone (its reader closed, a terminal hung up) loses
    the text, never the run: it is pointed at /dev/null, so no later write, nor Python's flush at exit
    (which would make the exit status 120), fails again."""
    try:
        print(text, file=sys.stderr)
    except OSError:
        try:
            fd, target = os.open(os.devnull, os.O_WRONLY), sys.stderr.fileno()
            if fd != target:
                os.dup2(fd, target)
                os.close(fd)
        except (OSError, ValueError):
            pass


def warn(message):
    emit(styled("codex-as: " + message, "33", 2))


def report(error):
    # Only messages written by codex-as are shown; other errors may quote file contents.
    own = type(error) is ValueError or getattr(error, "own_message", False)
    message = str(error) if own else "missing, unreadable or malformed credential/configuration; no unsafe repair performed."
    if not own and isinstance(error, OSError) and error.strerror:
        # The system's reason and the path quote no file: a full disk is no malformed credential. A relative name
        # may be an argument as the caller gave it.
        where = f"{error.filename}: " if isinstance(error.filename, str) and os.path.isabs(error.filename) else ""
        message = f"{where}{error.strerror}; no unsafe repair performed."
    emit(styled("codex-as: " + message, "31", 2))
