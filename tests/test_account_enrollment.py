"""Real launchers with fabricated login subprocesses and isolated controlling TTYs."""

import hashlib
import json
import importlib.util
import os
from pathlib import Path
import pty
import re
import select
import shutil
import subprocess
import sys
import time
import unittest
from io import StringIO
from unittest.mock import patch

from test_codex_as import CodexAs, FAKE, ROOT, SHELLS

CLAUDE_TOKEN = 'sk-ant-oat01-' + 'fabricated-sensitive-claude-' * 4
LABEL_PROMPT = 'Label for this account'


class Enrollment(unittest.TestCase):
    _base_setup = CodexAs.setUp
    snapshot = CodexAs.snapshot
    write_credential = CodexAs.write_credential
    run_as = CodexAs.run_as

    def setUp(self):
        self._base_setup()
        self.seed = self.base / "login-seed.json"
        self.seed.write_bytes((self.secret / "codex-B.json").read_bytes())
        fake = self.bin / "codex"
        fake.write_text(f"#!{sys.executable}\n" + r'''
import json, os, pathlib, sys
if sys.argv[1:] == ['-c', 'cli_auth_credentials_store="file"', 'login', '--device-auth']:
    dest = pathlib.Path(os.environ['CODEX_HOME'])
    assert dest != pathlib.Path(os.environ['HOME']) / '.codex'
    assert not (dest / 'auth.json').exists()
    assert all(os.isatty(n) for n in (0, 1, 2))
    print('FAKE device login', flush=True)
    if os.environ.get('LOGIN_FAIL'):
        sys.exit(1)
    (dest / 'auth.json').write_bytes(pathlib.Path(os.environ['FAKE_LOGIN_SEED']).read_bytes())
    (dest / 'auth.json').chmod(0o600)
    sys.exit(0)
''' + FAKE)
        self.env['FAKE_LOGIN_SEED'] = str(self.seed)
        claude_source = ROOT
        shutil.copy2(claude_source / 'bin/claude-as', self.command_bin / 'claude-as')
        if (claude_source / 'lib/claude-as').exists():
            shutil.copytree(claude_source / 'lib/claude-as', self.home / '.local/lib/claude-as')
        claude = self.bin / 'claude'
        claude.write_text(f'#!{sys.executable}\n' + r'''
import json, os, pathlib, sys, time, termios
if sys.argv[1:] == ['--version']:
    print(os.environ.get('CLAUDE_FAKE_VERSION', '2.1.296 (Claude Code)'))
    sys.exit(0)
if sys.argv[1:] == ['setup-token']:
    dest = pathlib.Path(os.environ['CLAUDE_CONFIG_DIR'])
    assert dest != pathlib.Path(os.environ['HOME']) / '.claude'
    assert os.isatty(0)
    assert os.umask(0o077) == 0o077
    pathlib.Path(os.environ['FAKE_LOGIN_HOME']).write_text(str(dest))
    url = os.environ.get('CLAUDE_FAKE_URL', 'https://claude.com/cai/oauth/authorize?state=fixture')
    print(f'\x1b]8;id=example;{url}\x07Sign in\x1b]8;;\x07', flush=True)
    if 'unknown' in url and not os.isatty(1):
        time.sleep(30)
    token = os.environ['CLAUDE_FAKE_TOKEN']
    variant = os.environ.get('CLAUDE_VARIANT', 'normal')
    frame = '\x1b[33mYour OAuth token (valid for 1 year):\x1b[0m\n\n' + token + '\n\nStore this token securely. You won\'t be able to see it again.\n'
    if variant == 'truncated':
        frame = frame.split('Store this token securely.')[0]
    if variant == 'different':
        frame += frame.replace(token, token + 'different')
    if variant == 'wrapped':
        frame = frame.replace(token, token[:35] + '\n' + token[35:])
    for i in range(0, len(frame), 7):
        sys.stdout.write(frame[i:i+7]); sys.stdout.flush()
    if variant == 'normal':
        print(frame, flush=True) # Repeated renderer frame must deduplicate.
    if os.environ.get('CLAUDE_ENROLLED_ELSEWHERE'):
        pathlib.Path(os.environ['CLAUDE_ENROLLED_ELSEWHERE']).touch(0o600)
    if os.environ.get('CLAUDE_DAMAGE_TTY'):
        changed = termios.tcgetattr(0)
        changed[3] &= ~(termios.ECHO | termios.ICANON)
        termios.tcsetattr(0, termios.TCSANOW, changed)
    sys.exit(1 if variant == 'failure' else 0)
fd = os.open('/dev/tty', os.O_RDWR)
flags = termios.tcgetattr(fd)[3]; os.close(fd)
record = {'args': sys.argv[1:], 'stdin': sys.stdin.read(), 'cwd': os.getcwd(),
          'selected': os.environ.get('CLAUDE_CODE_OAUTH_TOKEN') == os.environ['CLAUDE_FAKE_TOKEN'],
          'config_dir': os.environ.get('CLAUDE_CONFIG_DIR'), 'browser': os.environ.get('BROWSER'),
          'usage_file': os.environ.get('CODING_AGENT_KIT_USAGE_FILE'), 'token_id': os.environ.get('CODING_AGENT_KIT_TOKEN_ID'),
          'claude_pid': os.environ.get('CODING_AGENT_KIT_CLAUDE_PID'), 'pid': os.getpid(), 'umask': os.umask(0o077),
          'tty_flags': [bool(flags & termios.ECHO), bool(flags & termios.ICANON)]}
pathlib.Path(os.environ['FAKE_RECORD']).write_text(json.dumps(record))
print('stdout sentinel'); print('stderr sentinel', file=sys.stderr)
sys.exit(int(os.environ.get('FAKE_EXIT', '0')))
''')
        claude.chmod(0o700)
        self.env.update(CLAUDE_FAKE_TOKEN=CLAUDE_TOKEN, FAKE_LOGIN_HOME=str(self.base / 'login-home'))
        for source, subdir in (('completions/zsh', '.oh-my-zsh/custom/completions'),
                               ('completions/bash', '.local/share/bash-completion/completions')):
            shutil.copytree(ROOT / source, self.home / subdir, dirs_exist_ok=True)
        for name in ('CLAUDE_CODE_OAUTH_TOKEN', 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CONFIG_DIR',
                     'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY'):
            self.env.pop(name, None)

    def terminal(self, args, answers, env=None, tool='codex-as', input='original stdin\n', tty_output=False):
        master, slave = pty.openpty()
        stdout, stderr = self.base / 'stdout', self.base / 'stderr'
        incoming = self.base / 'stdin'
        incoming.write_text(input)
        # Child gets a controlling terminal, but original command I/O stays on files.
        command = r'''
import os, sys
os.setsid()
fd = os.open(sys.argv[1], os.O_RDWR)
os.close(fd)
os.execv(sys.argv[2], sys.argv[2:])
'''
        with incoming.open('rb') as inf, stdout.open('wb') as outf, stderr.open('wb') as errf:
            process = subprocess.Popen([sys.executable, '-c', command, os.ttyname(slave),
                                        str(self.command_bin / tool), *args], cwd=self.cwd,
                                       env=self.env | (env or {}), stdin=inf,
                                       stdout=slave if tty_output else outf, stderr=slave if tty_output else errf)
            output = bytearray()
            transcript = bytearray()
            remaining = list(answers)
            deadline = time.monotonic() + 12
            try:
                while process.poll() is None and time.monotonic() < deadline:
                    if select.select([master], [], [], .1)[0]:
                        try:
                            chunk = os.read(master, 4096)
                        except OSError:
                            break
                        if not chunk:
                            break
                        output.extend(chunk)
                        transcript.extend(chunk)
                        if remaining and remaining[0][0].encode() in output:
                            _, answer = remaining.pop(0)
                            os.write(master, answer.encode() + b'\n')
                            output.clear()
                code = process.wait(timeout=2)
                while select.select([master], [], [], 0)[0]:
                    try:
                        chunk = os.read(master, 4096)
                        if not chunk:
                            break
                        transcript.extend(chunk)
                    except OSError:
                        break
                return code, stdout.read_text(), stderr.read_text(), transcript.decode(errors='replace')
            finally:
                os.close(master)
                os.close(slave)
                if process.poll() is None:
                    process.kill()  # Only the isolated test launcher, never a real client.
                    process.wait()

    def test_terminal_drain_returns_at_eof(self):
        # A PTY can signal EOF with b'' instead of OSError. Keep the real
        # launcher/process, and inject that platform boundary after its exit.
        real_read, real_select = os.read, select.select
        state = {'fd': None, 'read': False}

        def eof_select(readers, writers, errors, timeout=None):
            if timeout == 0:
                state['fd'] = readers[0]
                return readers, [], []
            return real_select(readers, writers, errors, timeout)

        def eof_read(fd, count):
            if fd == state['fd']:
                if state['read']:
                    raise AssertionError('PTY drain continued reading after EOF')
                state['read'] = True
                return b''
            return real_read(fd, count)

        with patch.object(select, 'select', side_effect=eof_select), \
             patch.object(os, 'read', side_effect=eof_read):
            code, out, err, _ = self.terminal(['--help'], [], {'TERM': 'dumb'})
        self.assertEqual(code, 0)
        self.assertIn('Usage: codex-as', out)
        self.assertEqual(err, '')

    def test_prompt_colors_respect_preferences_and_preserve_client_io(self):
        # Removing destination-aware color or coloring native client streams
        # would break terminal readability, NO_COLOR, or machine-readable I/O.
        cases = [
            ({}, True),
            ({'CODING_AGENT_KIT_COLOR': 'always'}, True),
            ({'CODING_AGENT_KIT_COLOR': 'never'}, False),
            ({'CODING_AGENT_KIT_COLOR': 'invalid'}, True),
            ({'NO_COLOR': '1'}, False),
            ({'NO_COLOR': '1', 'CODING_AGENT_KIT_COLOR': 'always'}, False),
            ({'TERM': 'dumb'}, False),
            ({'TERM': 'dumb', 'CODING_AGENT_KIT_COLOR': 'always'}, False),
        ]
        baseline = {'TERM': 'xterm-256color', 'NO_COLOR': '', 'CODING_AGENT_KIT_COLOR': 'auto'}
        for tool in ('codex-as', 'claude-as'):
            for preferences, colored in cases:
                with self.subTest(tool=tool, preferences=preferences):
                    env = baseline | preferences
                    code, out, err, tty = self.terminal(['color-account'], [('[y/N]', 'n')], env, tool=tool)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(out, '')
                    self.assertEqual('\x1b[' in tty, colored)
                    forced = env['CODING_AGENT_KIT_COLOR'] == 'always' and not env['NO_COLOR'] and env['TERM'] != 'dumb'
                    self.assertEqual('\x1b[' in err, forced)
                    self.assertFalse((self.secret / ('codex-color-account.json' if tool == 'codex-as'
                                                    else 'claude-color-account')).exists())
            code, out, err, tty = self.terminal(['color-account'], [('[y/N]', 'y'), (LABEL_PROMPT, '')],
                                               baseline | {'FAKE_EXIT': '17'}, tool=tool)
            self.assertEqual(code, 17, err)
            self.assertEqual(out, 'stdout sentinel\n')
            self.assertEqual(err, 'stderr sentinel\n')
            self.assertRegex(tty, r'\x1b\[(?:1;)?33m')
            self.assertRegex(tty, r'\x1b\[(?:1;)?32m')
            self.assertNotIn(CLAUDE_TOKEN, tty + out + err)

    def test_help_errors_and_info_color_only_their_output_destination(self):
        baseline = {'TERM': 'xterm-256color', 'NO_COLOR': '', 'CODING_AGENT_KIT_COLOR': 'auto'}
        (self.secret / 'claude-work').write_text(CLAUDE_TOKEN + '\n')
        (self.secret / 'claude-work').chmod(0o600)
        for tool in ('codex-as', 'claude-as'):
            account = 'B' if tool == 'codex-as' else 'work'
            for args, style, expected_code in [(['--help'], '36', 0), (['invalid/name'], '31', 2 if tool == 'codex-as' else 1),
                                               (['--info', account], '36', 0)]:
                for attached, preferences, colored in [
                    (False, {}, False), (True, {}, True),
                    (False, {'CODING_AGENT_KIT_COLOR': 'always'}, True),
                    (True, {'CODING_AGENT_KIT_COLOR': 'never'}, False),
                    (True, {'NO_COLOR': '1', 'CODING_AGENT_KIT_COLOR': 'always'}, False),
                    (True, {'TERM': 'dumb', 'CODING_AGENT_KIT_COLOR': 'always'}, False),
                ]:
                    with self.subTest(tool=tool, args=args, attached=attached, preferences=preferences):
                        code, out, err, tty = self.terminal(args, [], baseline | preferences,
                                                           tool=tool, tty_output=attached)
                        self.assertEqual(code, expected_code)
                        shown = tty if attached else out + err
                        self.assertEqual('\x1b[' in shown, colored)
                        if colored:
                            self.assertRegex(shown, r'\x1b\[(?:1;)?' + style + 'm')
                            self.assertIn('\x1b[0m', shown)
                        if attached:
                            self.assertEqual(out + err, '')
                        elif args[0] in ('--help', '--info'):
                            self.assertEqual(err, '')
                        else:
                            self.assertEqual(out, '')
                        if args[0] == '--info':
                            # The styles wrap only the launcher's own words; the plain lines are unchanged.
                            plain = re.sub(r'\x1b\[[0-9;]*m', '', shown).replace('\r\n', '\n')
                            self.assertEqual(plain.splitlines()[0], f"{account} ({'Codex' if tool == 'codex-as' else 'Claude'})")
                            self.assertIn('not recorded yet', plain)
            # --info follows its own destination: a terminal on stderr alone leaves it plain.
            master, slave = pty.openpty()
            try:
                result = subprocess.run([str(self.command_bin / tool), '--info', account], env=self.env | baseline,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=slave,
                                        text=True, timeout=5)
            finally:
                os.close(slave)
                os.close(master)
            self.assertEqual(result.returncode, 0)
            self.assertNotIn('\x1b', result.stdout)
            self.assertIn('not recorded yet', result.stdout)
            # Completion and configuration output stays plain even when color is forced.
            for option in ('--list', '--labels', '--show-config'):
                result = subprocess.run([self.command_bin / tool, option],
                                        env=self.env | baseline | {'CODING_AGENT_KIT_COLOR': 'always'},
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('\x1b', result.stdout + result.stderr)

    def test_codex_enroll_continues_original_command_and_stdin(self):
        code, out, err, tty = self.terminal(['work', 'exec', '--json', 'login "two words"'],
                                          [('[y/N]', 'y')], {'FAKE_EXIT': '23'})
        self.assertEqual(code, 23, err)
        self.assertEqual(out, 'stdout sentinel\n')
        self.assertEqual(err, 'stderr sentinel\n')
        self.assertIn('FAKE device login', tty)
        target = self.secret / 'codex-work.json'
        self.assertTrue(target.read_bytes() == self.seed.read_bytes(), 'complete JSON changed')
        self.assertEqual(os.readlink(self.codex / 'accounts/work/auth.json'), str(target))
        self.assertEqual(self.auth.read_bytes(), self.root_auth)
        record = json.loads(self.record.read_text())
        self.assertEqual(record['stdin'], 'original stdin\n')
        self.assertEqual(record['args'][-3:], ['exec', '--json', 'login "two words"'])

    def test_codex_relogin_after_a_logout_inside_codex_launches_with_the_new_login(self):
        target, link = self.secret / 'codex-A.json', self.codex / 'accounts/A/auth.json'
        self.assertEqual(self.run_as(SHELLS[0], ['A', 'exec', 'prompt'], {'FAKE_MODE': 'logout'}).returncode, 0)
        self.assertFalse(os.path.lexists(link))
        # The steps of the exit warning: move the secret aside, then run codex-as A.
        target.rename(self.secret / 'revoked-A')
        code, out, err, _ = self.terminal(['A', 'exec', 'prompt'], [('[y/N]', 'y')])
        self.assertEqual((code, out, err), (0, 'stdout sentinel\n', 'stderr sentinel\n'))
        self.assertTrue(target.read_bytes() == self.seed.read_bytes(), 'complete JSON changed')
        self.assertEqual(os.readlink(link), str(target))
        self.assertEqual(self.run_as(SHELLS[0], ['A', 'exec', 'prompt']).returncode, 0)

    def test_missing_decline_and_login_failure_do_not_change_auth(self):
        for answers, env in [([('[y/N]', '')], {}), ([('[y/N]', 'y')], {'LOGIN_FAIL': '1'})]:
            code, out, _, _ = self.terminal(['work'], answers, env)
            self.assertNotEqual(code, 0)
            self.assertEqual(out, '')
            self.assertFalse((self.secret / 'codex-work.json').exists())
            self.assertEqual(self.auth.read_bytes(), self.root_auth)
            self.assertFalse(self.record.exists())

    def test_missing_without_tty_and_help_do_not_login(self):
        for shell in SHELLS:
            result = self.run_as(shell, ['work'])
            self.assertEqual((result.returncode, result.stderr),
                             (1, 'codex-as: no account work; an interactive controlling terminal is required to log in '
                                 'and save it.\n'))
            result = self.run_as(shell, ['work', '--help'])
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.secret / 'codex-work.json').exists())

    def test_claude_without_a_terminal_names_the_missing_account_or_label(self):
        def refused(*args):
            result = subprocess.run([self.command_bin / 'claude-as', *args], cwd=self.cwd, env=self.env, text=True,
                                    stdin=subprocess.DEVNULL, capture_output=True, start_new_session=True, timeout=10)
            self.assertEqual((result.returncode, result.stdout), (1, ''))
            return result.stderr

        self.assertEqual(refused('work'), 'claude-as: no account work; an interactive controlling terminal is required '
                                          'to log in and save it.\n')
        (self.secret / 'claude-work').write_text(CLAUDE_TOKEN + '\n')
        (self.secret / 'claude-work').chmod(0o600)
        self.assertEqual(refused('--label', 'work'), 'claude-as: an interactive controlling terminal is required to ask '
                                                     'for a label; without one, give it after NAME.\n')
        self.assertFalse(self.record.exists())

    def test_claude_enroll_capture_and_continue_without_token_output(self):
        code, out, err, tty = self.terminal(['work', '-p', 'setup-token "quoted"'],
                                          [('[y/N]', 'y'), (LABEL_PROMPT, '')], {'FAKE_EXIT': '19', 'BROWSER': 'original-browser'},
                                          tool='claude-as')
        self.assertEqual(code, 19, err)
        self.assertEqual(out, 'stdout sentinel\n')
        self.assertEqual(err, 'stderr sentinel\n')
        self.assertNotIn(CLAUDE_TOKEN, tty + out + err)
        self.assertIn('https://claude.com/cai/oauth/authorize', tty)
        target = self.secret / 'claude-work'
        self.assertTrue(target.read_text().strip() == CLAUDE_TOKEN)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        record = json.loads(self.record.read_text())
        self.assertTrue(record['selected'])
        self.assertEqual(record['args'], ['-p', 'setup-token "quoted"'])
        self.assertEqual(record['stdin'], 'original stdin\n')
        self.assertEqual(record['browser'], 'original-browser')
        self.assertIsNone(record['config_dir'])
        self.assertFalse(Path((self.base / 'login-home').read_text()).exists())

    def test_claude_capture_failure_and_manual_fallback_decline(self):
        for variant in ('truncated', 'different', 'failure'):
            code, out, _, tty = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, ''), ('[y/N]', 'n')],
                                             {'CLAUDE_VARIANT': variant}, tool='claude-as')
            self.assertNotEqual(code, 0)
            self.assertEqual(out, '')
            self.assertFalse((self.secret / 'claude-work').exists())
            self.assertNotIn(CLAUDE_TOKEN, tty)

    def test_claude_existing_token_conflicts_and_safety(self):
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n'); target.chmod(0o600)
        for env in ({'ANTHROPIC_API_KEY': 'fabricated-secret'}, {'CLAUDE_CODE_OAUTH_TOKEN': 'fabricated-secret'}):
            code, _, err, _ = self.terminal(['work'], [], env, tool='claude-as')
            self.assertNotEqual(code, 0)
            self.assertNotIn('fabricated-secret', err)
            self.assertFalse(self.record.exists())
        for args in (['work', 'setup-token'], ['work', '--bare'], ['../work'],
                     ['work', '-p', 'auth', 'logout'], ['work', '-c', 'auth', 'logout'],
                     ['work', '--', 'auth', 'logout'], ['work', '--debug-file', 'file', '-p', 'auth', 'logout'],
                     ['work', '--allowedTools', 'Read', 'Write', '-p', 'auth', 'logout'],
                     ['work', '--allowedTools=Read', 'auth', 'logout'],
                     ['work', '--resume', '-', 'auth', 'logout']):
            self.record.unlink(missing_ok=True)
            code, _, _, _ = self.terminal(args, [], tool='claude-as')
            self.assertNotEqual(code, 0)
            self.assertFalse(self.record.exists())
        hard = self.base / 'hard'; os.link(target, hard)
        code, _, _, _ = self.terminal(['work'], [], tool='claude-as')
        self.assertNotEqual(code, 0)

    def test_claude_refuses_names_that_start_with_a_dash(self):
        # As in codex-as: a mistyped option is refused, never offered for enrolment.
        before = sorted(path.name for path in self.secret.iterdir())
        invalid = 'claude-as: invalid account name (ASCII letters, digits, _ or -; no leading -).\n'
        hint = 'claude-as: {0} is not a claude-as option; native options go after NAME (claude-as NAME {0} ...)\n'
        for args, message in ((['-x'], hint.format('-x')), (['-'], hint.format('-')), (['-c'], hint.format('-c')),
                              (['-x', '--help'], hint.format('-x')), (['-p', 'work'], hint.format('-p')),
                              # Not an own option: native login is not part of the kit.
                              (['--enroll-native', 'work'], hint.format('--enroll-native')),
                              (['--enroll-native'], hint.format('--enroll-native')),
                              (['--list', 'x'], invalid), (['--show-config', 'x'], invalid),
                              (['-l', 'x'], invalid), (['--label'], invalid)):
            with self.subTest(args=args):
                self.record.unlink(missing_ok=True)
                code, out, err, tty = self.terminal(args, [('[y/N]', 'y')], tool='claude-as')
                self.assertEqual((code, out, err), (1, '', message))
                self.assertEqual(tty, '')
                self.assertFalse(self.record.exists())
        self.assertEqual(sorted(path.name for path in self.secret.iterdir()), before)
        # A name may still contain - after its first character.
        code, _, _, tty = self.terminal(['work-2'], [('[y/N]', 'n')], tool='claude-as')
        self.assertNotEqual(code, 0)
        self.assertIn('Account work-2 does not exist.', tty)

    def test_claude_version_and_help_after_a_name_are_claude_codes_own(self):
        # Before NAME, -v and --version print the kit's version; after it, native Claude
        # answers, without a token and without enrolment, even for a missing account.
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n'); target.chmod(0o600)
        for account in ('work', 'missing'):
            with self.subTest(account=account):
                code, out, err, tty = self.terminal([account, '--version'], [], tool='claude-as')
                self.assertEqual((code, out, err, tty), (0, '2.1.296 (Claude Code)\n', '', ''))
                self.record.unlink(missing_ok=True)
                code, out, err, tty = self.terminal([account, '-v'], [], tool='claude-as')
                self.assertEqual((code, tty), (0, ''), err)
                record = json.loads(self.record.read_text())
                self.assertEqual(record['args'], ['-v'])
                self.assertFalse(record['selected'])
                self.assertIsNone(record['usage_file'])
        self.assertFalse((self.secret / 'claude-missing').exists())
        code, out, err, _ = self.terminal(['-v'], [], tool='claude-as')
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(out.startswith('coding-agent-kit '), out)

    def test_claude_wrapped_capture_policy_and_manual_fallback(self):
        code, _, err, tty = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, '')],
                                         {'CLAUDE_VARIANT': 'wrapped'}, tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertNotIn(CLAUDE_TOKEN, tty)
        (self.secret / 'claude-work').unlink()
        cache = self.home / '.claude/remote-settings.json'
        cache.parent.mkdir(mode=0o700)
        cache.write_text('{"policy": "fixture"}')
        code, _, err, _ = self.terminal(['work'], [], tool='claude-as')
        self.assertNotEqual(code, 0)
        self.assertIn('managed policy', err)
        cache.write_text('{}')
        code, _, err, _ = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, ''), ('[y/N]', 'y'),
                                                  ('input hidden', CLAUDE_TOKEN)],
                                       {'CLAUDE_FAKE_VERSION': '2.1.295 (Claude Code)'}, tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertTrue((self.secret / 'claude-work').read_text().strip() == CLAUDE_TOKEN)

    def test_claude_capture_takes_newer_releases_and_leaves_an_unknown_url_to_the_manual_way(self):
        url = 'https://claude.ai/oauth/authorize?fixture'
        code, _, err, tty = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, '')],
                                          {'CLAUDE_FAKE_VERSION': '2.1.355 (Claude Code)', 'CLAUDE_FAKE_URL': url}, tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertIn(url, tty)
        self.assertNotIn(CLAUDE_TOKEN, tty)
        self.assertEqual((self.secret / 'claude-work').read_text().strip(), CLAUDE_TOKEN)
        (self.secret / 'claude-work').unlink()
        launcher = self.home / '.local/lib/claude-as/launch.py'
        text = launcher.read_text()
        self.assertEqual(text.count('URL_TIMEOUT = 60 '), 1)
        launcher.write_text(text.replace('URL_TIMEOUT = 60 ', 'URL_TIMEOUT = 1 '))
        for given in ({'CLAUDE_FAKE_URL': 'https://unknown.example/login'}, {'CLAUDE_FAKE_VERSION': 'no version'}):
            with self.subTest(given=given):
                code, _, err, tty = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, ''), ('[y/N]', 'y'),
                                                             ('input hidden', CLAUDE_TOKEN)], given, tool='claude-as')
                self.assertEqual(code, 0, err)
                self.assertNotIn('Authorize using', tty)
                self.assertEqual((self.secret / 'claude-work').read_text().strip(), CLAUDE_TOKEN)
                (self.secret / 'claude-work').unlink()

    def test_completion_lists_safe_names_without_opening_secrets_or_cli(self):
        (self.secret / 'claude-good').write_text('not a token')
        (self.secret / 'claude-good').chmod(0o600)
        (self.secret / 'codex-C.json').write_text('not JSON')
        (self.secret / 'codex-C.json').chmod(0o600)
        (self.secret / 'codex-linked.json').symlink_to(self.secret / 'codex-A.json')
        hard = self.secret / 'claude-hard'
        os.link(self.secret / 'claude-good', hard)
        # Both hardlinked names are excluded, even though only metadata is read.
        bash = shutil.which('bash')
        if bash:
            command = 'source "$HOME/.local/share/bash-completion/completions/codex-as"; COMP_WORDS=(codex-as ""); COMP_CWORD=1; _codex_as; printf "%s\\n" "${COMPREPLY[@]}"'
            result = subprocess.run([bash, '--noprofile', '--norc', '-c', command], env=self.env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ['A', 'B', 'C'])
        zsh = shutil.which('zsh')
        if zsh:
            command = '_describe() { [[ $1 == -t ]] || return 0; shift 2; shift; print -rl -- "${(@P)1}"; }; CURRENT=2; words=(codex-as ""); source "$HOME/.oh-my-zsh/custom/completions/_codex-as"'
            result = subprocess.run([zsh, '-f', '-c', command], env=self.env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ['A', 'B', 'C'])
        self.assertFalse(self.record.exists(), 'completion launched the CLI')

    def test_capture_never_displays_incomplete_authorization_url(self):
        path = ROOT / 'lib/claude-as/launch.py'
        spec = importlib.util.spec_from_file_location('claude_capture', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tty = StringIO()
        capture = module.Capture(tty)
        capture.feed(b'https://claude.com/cai/oauth/authorize?sta')
        self.assertEqual(tty.getvalue(), '')
        capture.feed(b'te=fixture\n\n')
        self.assertIn('?state=fixture', tty.getvalue())
        for url in ('https://claude.ai/login', 'https://claude.ai.example/oauth/authorize', 'http://claude.ai/oauth/authorize'):
            capture.feed(url.encode() + b'\n\n')
        self.assertEqual(tty.getvalue().count('Authorize using'), 1)

    def test_capture_shows_each_new_notice_of_the_hidden_screen_once(self):
        spec = importlib.util.spec_from_file_location('claude_capture', ROOT / 'lib/claude-as/launch.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tty = StringIO()
        capture = module.Capture(tty)
        retry, partial = module.NOTICES.values()
        # Claude Code 2.1.355 draws the screen again for each key and each step of its spinner.
        for screen, shown in (('Paste code here if prompted', ''), ("That doesn't look like the full code.", partial),
                              ('Paste code here if prompted', ''), ("That doesn't look like the full code.", partial),
                              ('Finishing sign-in', ''), ("That code wasn't accepted. Press Enter to retry", retry),
                              ('Retrying sign-in', ''), ("That code wasn't accepted. Press Enter to retry", retry)):
            tty.truncate(0), tty.seek(0)
            capture.feed(f'Welcome to Claude Code v2.1.355\n\n {screen}'.encode())
            capture.feed(b'\n')
            self.assertEqual(tty.getvalue(), shown)

    def test_codex_import_preserves_crlf_and_unknown_fields_byte_for_byte(self):
        self.seed.write_bytes(self.seed.read_bytes().replace(b', ', b',\r\n'))
        code, _, err, _ = self.terminal(['work', 'exec', 'prompt'], [('[y/N]', 'y')])
        self.assertEqual(code, 0, err)
        self.assertTrue((self.secret / 'codex-work.json').read_bytes() == self.seed.read_bytes(), 'JSON bytes changed')

    def test_additional_provider_and_endpoint_selectors_are_refused(self):
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n'); target.chmod(0o600)
        names = ['CLAUDE_CODE_USE_ANTHROPIC_AWS', 'CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD',
                 'CLAUDE_CODE_USE_MANTLE', 'CLAUDE_CODE_USE_GATEWAY', 'CLAUDE_CODE_CUSTOM_OAUTH_URL',
                 'CLAUDE_CODE_API_BASE_URL', 'CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST',
                 'CLAUDE_CODE_GATEWAY_TOKEN_FILE_DESCRIPTOR', 'CLAUDE_CODE_WEBSOCKET_AUTH_FILE_DESCRIPTOR',
                 'ANTHROPIC_UNIX_SOCKET', 'ANTHROPIC_CUSTOM_HEADERS', 'CLAUDE_CODE_OAUTH_CLIENT_ID',
                 'CLAUDE_CODE_HOST_AUTH_ENV_VAR', 'CLAUDE_CODE_HOST_CREDS_FILE',
                 'CLAUDE_SESSION_INGRESS_TOKEN_FILE', 'CLAUDE_BG_AUTH_SNAPSHOT_PATH']
        for name in names:
            with self.subTest(name=name):
                self.record.unlink(missing_ok=True)
                code, _, err, _ = self.terminal(['work'], [], {name: 'fabricated-conflict-secret'}, tool='claude-as')
                self.assertNotEqual(code, 0)
                self.assertIn(name, err)
                self.assertNotIn('fabricated-conflict-secret', err)
                self.assertFalse(self.record.exists())
        config = self.home / '.claude/settings.json'
        config.parent.mkdir(mode=0o700, exist_ok=True)
        for data in ({'forceLoginGatewayUrl': ''}, {'env': {'CLAUDE_CODE_USE_MANTLE': 'fixture'}}):
            config.write_text(json.dumps(data))
            code, _, _, _ = self.terminal(['work'], [], tool='claude-as')
            self.assertNotEqual(code, 0)

    def test_codex_auth_feature_overrides_are_refused_before_login(self):
        for shell in SHELLS:
            result = self.run_as(shell, ['work', '--enable', 'use_agent_identity'])
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.secret / 'codex-work.json').exists())
            self.assertIn('authentication feature', result.stderr.lower())
            # Disabling it, or choosing the keyring backend file auth ignores, changes no login;
            # only the missing terminal stops this enrollment.
            for args in (['--disable', 'use_agent_identity'], ['--enable', 'secret_auth_storage']):
                result = self.run_as(shell, ['work', *args])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('terminal', result.stderr.lower())
            result = self.run_as(shell, ['work', '--disable', 'use_agent_identity'])
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.secret / 'codex-work.json').exists())
            self.assertIn('terminal', result.stderr.lower())

    def test_unknown_source_flags_and_unsupported_services_refuse_before_enrollment(self):
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n'); target.chmod(0o600)
        for flag in ('--managed-settings', '--project-config-root', '--sdk-url', '--client-data-url',
                     '--remote', '--cloud', '--teleport', '--remote-control', '--rc', '--unknown-new-flag'):
            code, out, err, tty = self.terminal(['work', flag, 'fixture'], [], tool='claude-as')
            self.assertNotEqual(code, 0)
            self.assertEqual(out, '')
            self.assertEqual(tty, '')
            self.assertFalse((self.base / 'login-home').exists())
        for command in ('login', 'logout'):
            for shell in SHELLS:
                result = self.run_as(shell, ['work', command])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('unsupported subcommand', result.stderr)
        # update runs as plain codex in the root home: no account and no login needed.
        for shell in SHELLS:
            result = self.run_as(shell, ['work', 'update'])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((self.secret / 'codex-work.json').exists())

    def test_claude_optional_and_variadic_values_are_not_commands(self):
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n'); target.chmod(0o600)
        args = ['work', '--allowedTools', 'Read', 'auth', '--model', 'setup-token', '-p', 'auth is a prompt']
        code, _, err, _ = self.terminal(args, [], tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(self.record.read_text())['args'], args[1:])
        code, _, err, _ = self.terminal(['work', '--resume', 'auth', '-p', 'normal prompt'], [], tool='claude-as')
        self.assertEqual(code, 0, err)

    def test_config_directory_empty_and_literal_tilde_match_native_loading(self):
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n'); target.chmod(0o600)
        for env, folder in [({'CLAUDE_CONFIG_DIR': ''}, self.home / '.claude'),
                            ({'CLAUDE_CONFIG_DIR': '~/.claude'}, self.cwd / '~/.claude')]:
            folder.mkdir(parents=True, mode=0o700, exist_ok=True)
            settings = folder / 'settings.json'
            settings.write_text('{"forceLoginGatewayUrl": "https://example.invalid"}')
            code, _, _, _ = self.terminal(['work'], [], env, tool='claude-as')
            self.assertNotEqual(code, 0)
            self.assertFalse(self.record.exists())
            settings.unlink()

    def test_native_authorization_tty_settings_do_not_leak_into_final_client(self):
        code, _, err, _ = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, '')],
                                       {'CLAUDE_DAMAGE_TTY': '1'}, tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(self.record.read_text())['tty_flags'], [True, True])

    @property
    def state(self):
        return self.home / '.local/state/coding-agent-kit/accounts'

    def test_claude_label_is_asked_after_the_confirmation_and_saved_after_the_token(self):
        code, _, err, tty = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, '  alice@example.com  ')],
                                          tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertLess(tty.index('[y/N]'), tty.index(LABEL_PROMPT))
        self.assertLess(tty.index(LABEL_PROMPT), tty.index('Credentials saved'))
        label = self.state / 'claude-work.json'
        self.assertEqual(json.loads(label.read_text()), {'label': 'alice@example.com'})
        self.assertEqual(label.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)

    def test_claude_refused_labels_are_asked_again_and_a_pasted_token_is_never_stored(self):
        code, _, err, tty = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, CLAUDE_TOKEN),
                                                     ('refused', 'x' * 101), ('refused', 'ok label')],
                                          tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertIn('Label refused: it looks like a token.', tty)
        self.assertIn('Label refused: it is longer than 100 characters.', tty)
        self.assertEqual(json.loads((self.state / 'claude-work.json').read_text()), {'label': 'ok label'})
        for path in self.state.iterdir():
            self.assertNotIn(CLAUDE_TOKEN, path.read_text())

    def test_claude_label_problems_point_at_claude_as_label_and_keep_the_token(self):
        # Three refused labels: none is saved, and the enrolment goes on.
        code, _, err, tty = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, CLAUDE_TOKEN),
                                                     ('refused', 'x' * 101), ('refused', CLAUDE_TOKEN)],
                                          tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertIn('No label saved; set one later with claude-as --label.\n', tty.replace('\r\n', '\n'))
        self.assertLess(tty.index('No label saved'), tty.index('Credentials saved'))
        self.assertFalse((self.state / 'claude-work.json').exists())
        self.assertEqual((self.secret / 'claude-work').read_text(), CLAUDE_TOKEN + '\n')
        # A label the state directory cannot take: the token stays saved and Claude starts.
        self.state.mkdir(parents=True, mode=0o700, exist_ok=True)  # the first launch may have made it
        self.state.chmod(0o755)
        code, _, err, _ = self.terminal(['other'], [('[y/N]', 'y'), (LABEL_PROMPT, 'other label')], tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertIn('claude-as: the label was not saved; set it with claude-as --label.\n', err)
        self.assertFalse((self.state / 'claude-other.json').exists())
        self.assertEqual((self.secret / 'claude-other').read_text(), CLAUDE_TOKEN + '\n')
        self.assertTrue(json.loads(self.record.read_text())['selected'], 'Claude did not start with the token')

    def test_claude_without_a_label_saves_none_and_a_declined_login_saves_nothing(self):
        code, _, err, _ = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, '')], tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertFalse((self.state / 'claude-work.json').exists())
        code, _, _, _ = self.terminal(['other'], [('[y/N]', 'y'), (LABEL_PROMPT, 'never saved'), ('[y/N]', 'n')],
                                      {'CLAUDE_VARIANT': 'failure'}, tool='claude-as')
        self.assertNotEqual(code, 0)
        self.assertFalse((self.secret / 'claude-other').exists())
        self.assertFalse((self.state / 'claude-other.json').exists(), 'a label was saved without a token')

    def test_set_label_changes_and_clears_a_label_without_reading_the_token(self):
        target = self.secret / 'claude-work'
        target.write_text('not a token\n')  # safe but unusable: reading it would fail
        target.chmod(0o600)
        label = self.state / 'claude-work.json'
        code, out, err, tty = self.terminal(['--label', 'work', 'Work account'], [], tool='claude-as')
        self.assertEqual((code, out, tty), (0, '', ''), err)
        self.assertEqual(err, 'claude-as: label of work set.\n')
        self.assertEqual(json.loads(label.read_text()), {'label': 'Work account'})
        code, out, err, tty = self.terminal(['--set-label', 'work', 'replacement'], [], tool='claude-as')
        self.assertEqual((code, out, tty), (1, '', ''))
        self.assertIn('not a claude-as option', err)
        self.assertNotIn('replacement', err)
        self.assertEqual(json.loads(label.read_text()), {'label': 'Work account'})
        code, _, err, _ = self.terminal(['--label', 'work'], [('Label for account work', 'From the terminal')],
                                        tool='claude-as')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(label.read_text()), {'label': 'From the terminal'})
        code, _, err, _ = self.terminal(['--label', 'work', ''], [], tool='claude-as')
        self.assertEqual((code, err), (0, 'claude-as: label of work cleared.\n'))
        self.assertFalse(label.exists())
        for args, message in ((['--label', 'missing', 'x'], 'no account missing'),
                              (['--label', 'work', 'sk-ant-oat01-x'], 'label refused: it looks like a token'),
                              (['--label', '-x', 'y'], 'invalid account name')):
            with self.subTest(args=args):
                code, out, err, _ = self.terminal(args, [], tool='claude-as')
                self.assertEqual((code, out), (1, ''))
                self.assertIn(message, err)
        self.assertFalse(label.exists())
        self.assertFalse(self.record.exists())

    def test_claude_passes_the_usage_file_and_token_id_to_its_child(self):
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n')
        target.chmod(0o600)
        outer = {'CODING_AGENT_KIT_USAGE_FILE': str(self.base / 'outer.usage.json'), 'CODING_AGENT_KIT_TOKEN_ID': 'outer',
                 'CODING_AGENT_KIT_CLAUDE_PID': '1'}
        code, _, err, _ = self.terminal(['work'], [], outer, tool='claude-as')
        self.assertEqual(code, 0, err)
        record = json.loads(self.record.read_text())
        self.assertEqual(record['usage_file'], str(self.state / 'claude-work.usage.json'))
        self.assertEqual(record['token_id'], hashlib.sha256(CLAUDE_TOKEN.encode()).hexdigest()[:16])
        # claude-as becomes claude (exec), so its pid is the session's: the status line's anchor.
        self.assertEqual(record['claude_pid'], str(record['pid']))
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        self.assertFalse((self.state / 'claude-work.usage.json').exists(), 'the launcher wrote usage itself')
        # A state directory others can read is never handed on, and the outer values are not inherited.
        self.state.chmod(0o755)
        code, _, err, _ = self.terminal(['work'], [], outer, tool='claude-as')
        self.assertEqual(code, 0, err)
        record = json.loads(self.record.read_text())
        self.assertEqual((record['usage_file'], record['token_id'], record['claude_pid']), (None, None, None))

    def test_claude_keeps_the_callers_umask_and_the_token_stays_private(self):
        self.addCleanup(os.umask, os.umask(0o027))
        for args, answers in ((['work', '--help'], []), (['work'], [('[y/N]', 'y'), (LABEL_PROMPT, '')]), (['work'], [])):
            with self.subTest(args=args, answers=answers):
                self.record.unlink(missing_ok=True)
                code, _, err, _ = self.terminal(args, answers, tool='claude-as')
                self.assertEqual(code, 0, err)
                self.assertEqual(json.loads(self.record.read_text())['umask'], 0o027)
        self.assertEqual((self.secret / 'claude-work').stat().st_mode & 0o777, 0o600)

    def test_claude_token_that_cannot_be_saved_names_the_file_and_the_reason(self):
        target = self.secret / 'claude-work'
        code, out, err, tty = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, 'a label')],
                                            {'CLAUDE_ENROLLED_ELSEWHERE': str(target)}, tool='claude-as')
        self.assertEqual((code, out, err),
                         (1, '', f'claude-as: {target}: the new token could not be saved (File exists).\n'))
        self.assertNotIn(CLAUDE_TOKEN, tty)
        self.assertEqual(target.read_text(), '', "the other enrolment's file was replaced")
        self.assertFalse((self.state / 'claude-work.json').exists(), 'a label was saved without a token')
        self.assertFalse(self.record.exists(), 'Claude started without a saved token')

    def test_claude_enrolment_drops_the_usage_of_an_earlier_login_and_keeps_its_label(self):
        self.state.mkdir(parents=True, mode=0o700)
        usage, label = self.state / 'claude-work.usage.json', self.state / 'claude-work.json'
        other = self.state / 'claude-other.usage.json'
        for path in (usage, other):
            path.write_text('{}\n')
        label.write_text('{"label": "Work"}\n')
        code, _, _, _ = self.terminal(['work'], [('[y/N]', 'n')], tool='claude-as')
        self.assertEqual((code, usage.exists()), (1, True), 'a declined enrolment dropped the usage')
        code, _, err, _ = self.terminal(['work'], [('[y/N]', 'y'), (LABEL_PROMPT, '')], tool='claude-as')
        self.assertEqual((code, usage.exists()), (0, False), err)
        self.assertEqual((label.read_text(), other.read_text()), ('{"label": "Work"}\n', '{}\n'))

    def test_claude_ignores_and_keeps_a_native_login_layout(self):
        """<secrets_dir>/native-claude-accounts is no part of the kit: its names are neither listed, labelled
        nor described, such a name is a missing account that claude-as offers to enroll, and the
        directory stays exactly as it was."""
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n')
        target.chmod(0o600)
        layout = self.secret / 'native-claude-accounts'
        (layout / 'legacy/config').mkdir(parents=True)
        (layout / 'legacy/config/.claude.json').write_text('{"oauthAccount": {}}\n')
        (layout / 'legacy/account.json').write_text('{"name": "legacy", "label": "Legacy"}\n')
        for path in (layout, layout / 'legacy', layout / 'legacy/config'):
            path.chmod(0o700)
        for path in (layout / 'legacy/config/.claude.json', layout / 'legacy/account.json'):
            path.chmod(0o600)

        def tree():
            return {str(path.relative_to(layout)): (path.lstat().st_mode, path.lstat().st_mtime_ns,
                                                    path.read_bytes() if path.is_file() else None)
                    for path in sorted(layout.rglob('*'))}

        before = tree()
        for args, expected in ((['--list'], (0, 'work\n', '')), (['--labels'], (0, 'work\n', '')),
                               (['--info', 'legacy'], (1, '', 'claude-as: no account legacy.\n'))):
            with self.subTest(args=args):
                code, out, err, tty = self.terminal(args, [], tool='claude-as')
                self.assertEqual((code, out, err, tty), (*expected, ''))
        code, out, err, tty = self.terminal(['legacy'], [('[y/N]', 'n')], tool='claude-as')
        self.assertEqual((code, out, err), (1, '', 'claude-as: cancelled; no credentials saved or client launched.\n'))
        self.assertIn('Existing accounts: work', tty)
        self.assertIn('Account legacy does not exist. Login and save a new account?', tty)
        self.assertFalse(self.record.exists(), 'a declined enrolment started Claude Code')
        self.assertFalse((self.secret / 'claude-legacy').exists())
        self.assertEqual(tree(), before)

    def test_claude_reserve_flag_errors_name_the_problem_and_start_nothing(self):
        target = self.secret / 'claude-work'
        target.write_text(CLAUDE_TOKEN + '\n')
        target.chmod(0o600)
        for args, message in ((['--reserve-5h', '10'], 'an account name must follow --reserve-5h and --reserve-weekly.'),
                              (['--reserve-5h=10', 'work'], '--reserve-5h=VALUE is not accepted; write --reserve-5h VALUE.'),
                              (['--reserve-5h', '101', 'work'], '--reserve-5h takes a number from 0 through 100, or off, '
                                                                'as the next argument.'),
                              (['--reserve-weekly', 'x', 'work'], '--reserve-weekly takes a number from 0 through 100, '
                                                                  'or off, as the next argument.'),
                              (['--reserve-5h', '1', '--reserve-5h', '2', 'work'], '--reserve-5h is given twice.'),
                              (['--reserve-weekly', '5', '--list'], 'an account name must follow --reserve-5h and '
                                                                    '--reserve-weekly.'),
                              (['--reserve', '10', 'work'], '--reserve is not a claude-as option; native options go '
                                                            'after NAME (claude-as NAME --reserve ...)')):
            with self.subTest(args=args):
                self.record.unlink(missing_ok=True)
                code, out, err, tty = self.terminal(args, [], tool='claude-as')
                self.assertEqual((code, out, err, tty), (1, '', f'claude-as: {message}\n', ''))
                self.assertFalse(self.record.exists(), 'a flag error started Claude Code')



del CodexAs  # unittest should collect only this module's enrollment cases.

if __name__ == '__main__':
    unittest.main()
