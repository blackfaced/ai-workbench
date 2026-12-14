#!/usr/bin/env python3
"""Approve trusted tests and configured read queries; defer all other calls."""
import json
import os
import re
import sys


_ENV_KEY_RE = re.compile(r'[A-Z][A-Z0-9_]*')
_ENV_VAL_RE = re.compile(r'(?:\$PWD(?:/[A-Za-z0-9_./:@%+=,-]*)?|[A-Za-z0-9_./:@%+=,-]*)')
_TIMEOUT_PROG_RE = re.compile(r'[A-Za-z0-9_./-]+')
_TIMEOUT_OPT_RE = re.compile(r'--(?:kill-after|signal)=[A-Za-z0-9_.]+')
_TIMEOUT_DUR_RE = re.compile(r'\d+(?:\.\d+)?[smhd]?')
_PROG_TOKEN_RE = re.compile(r'[A-Za-z0-9_./ -]+')
_PYTHON_ANY_RE = re.compile(r'python(?:\d+(?:\.\d+)*)?')
_PYTHON3_RE = re.compile(r'python(?:3(?:\.\d+)?)?')
_TEST_PY_RE = re.compile(r'test_[^/]*\.py')
_LOCALE_ENV_RE = re.compile(r'(?:LC_ALL|LANG|LC_CTYPE)=[A-Za-z0-9_.@-]+')
_DIGITS_RE = re.compile(r'\d+')
_SIGNED_DIGITS_RE = re.compile(r'[+-]?\d+')
_NEG_DIGITS_RE = re.compile(r'-\d+')
_QUOTED_RE = re.compile(r''' '[^']*' | "(?:[^"\\]|\\.)*" ''', re.X)
_GLOB_RE = re.compile(r'[*?\[]')
_PURE_GLOB_OPTIONS = frozenset({'ls', 'cat', 'head', 'tail', 'wc', 'grep', 'egrep', 'fgrep', 'nl', 'cut', 'echo'})
_STD_BIN_DIRS = frozenset({'/usr/bin', '/bin', '/opt/homebrew/bin', '/usr/local/bin'})


def _shlex_split(text):
    if "'" not in text and '"' not in text and '\\' not in text:
        return text.split()
    import shlex
    return shlex.split(text)


def _shlex_join(args):
    import shlex
    return shlex.join(args)


def _shlex_quote(text):
    import shlex
    return shlex.quote(text)


UNSAFE_ENV_KEYS = {
    'PATH', 'HOME', 'SHELL', 'IFS', 'ENV', 'BASH_ENV', 'TMPDIR', 'CDPATH',
    'PYTHONSTARTUP', 'PYTHONHOME', 'PYTHONEXECUTABLE', 'PYTHONUSERBASE',
    'PYTHONINSPECT', 'PYTHONWARNINGS',
    'NODE_OPTIONS', 'NODE_PATH', 'PERL5OPT', 'PERL5LIB', 'RUBYOPT', 'RUBYLIB',
    'EDITOR', 'VISUAL', 'PAGER', 'GIT_PAGER', 'GIT_EDITOR', 'GIT_SSH',
    'GIT_SSH_COMMAND', 'GIT_EXEC_PATH', 'GIT_DIR', 'GIT_WORK_TREE',
    'GIT_INDEX_FILE', 'GIT_TEMPLATE_DIR', 'KUBECONFIG', 'DOCKER_HOST',
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
    'RIPGREP_CONFIG_PATH',
}
UNSAFE_ENV_PREFIXES = (
    'LD_', 'DYLD_', 'GIT_CONFIG', 'ANTHROPIC_', 'OPENAI_', 'AWS_', 'GOOGLE_', 'CLAUDE_',
)


def safe_test_env(token):
    if '=' not in token:
        return False
    key, value = token.split('=', 1)
    if not _ENV_KEY_RE.fullmatch(key):
        return False
    if key in UNSAFE_ENV_KEYS or key.startswith(UNSAFE_ENV_PREFIXES):
        return False
    return _ENV_VAL_RE.fullmatch(value) is not None


def strip_env_and_timeout(args):
    """Strip safe non-loader env assignments and an optional numeric timeout wrapper."""
    while args and safe_test_env(args[0]):
        args = args[1:]
    if args and os.path.basename(args[0]) in {'timeout', 'gtimeout'} and _TIMEOUT_PROG_RE.fullmatch(args[0]):
        rest = args[1:]
        i = 0
        while i < len(rest) and rest[i].startswith('-'):
            if rest[i] in {'--preserve-status', '--foreground', '-v', '--verbose'}:
                i += 1
            elif rest[i] in {'-k', '-s', '--kill-after', '--signal'} and i + 1 < len(rest):
                i += 2
            elif _TIMEOUT_OPT_RE.fullmatch(rest[i]):
                i += 1
            else:
                return []
        if i + 1 >= len(rest) or not _TIMEOUT_DUR_RE.fullmatch(rest[i]):
            return []
        args = rest[i + 1:]
    if args[:2] == ['uv', 'run']:
        args = args[2:]
        while args and args[0] in {'--offline', '--no-sync', '--frozen', '--no-env-file'}:
            args = args[1:]
    return args


def test_invocation(args):
    args = strip_env_and_timeout(args)
    if not args or not _PROG_TOKEN_RE.fullmatch(args[0]):
        return False
    program = os.path.basename(args[0])
    if program in {'pytest', 'vitest', 'jest'}:
        return True
    if program == 'go':
        return (args[1:2] == ['test']
                and not any(a == '-exec' or a.startswith('-exec=') for a in args[2:]))
    if program == 'cargo':
        return args[1:2] == ['test']
    if program in {'npm', 'pnpm', 'yarn'}:
        if args[1:2] == ['test']:
            return True
        return program in {'npm', 'pnpm'} and args[1:3] == ['run', 'test']
    if program in {'mvn', 'mvnw'}:
        goals = [a for a in args[1:] if not a.startswith('-')]
        return (bool(goals) and all(g in {'test', 'test-compile', 'compile'} for g in goals)
                and not any(a.startswith('-Dexec.') for a in args[1:]))
    if program in {'gradle', 'gradlew'}:
        tasks = [a for a in args[1:] if not a.startswith('-')]
        return bool(tasks) and all(t in {'test', 'check', 'compileJava', 'compileTestJava'} for t in tasks)
    if not _PYTHON_ANY_RE.fullmatch(program):
        return False
    operands = args[1:]
    while operands and operands[0] in {'-B', '-u', '-I', '-O', '-OO'}:
        operands = operands[1:]
    if operands[:1] == ['-m']:
        return len(operands) >= 2 and operands[1] in {'pytest', 'unittest'}
    if operands[:1] == ['--']:
        operands = operands[1:]
    return (bool(operands) and not operands[0].startswith('-')
            and _TEST_PY_RE.fullmatch(os.path.basename(operands[0])) is not None)


def static_check_command(args):
    """Recognize read-only syntax checks, linters, typecheckers and version/package queries."""
    args = strip_env_and_timeout(args)
    if not args or not _PROG_TOKEN_RE.fullmatch(args[0]):
        return False
    program = os.path.basename(args[0])
    rest = args[1:]

    def _ruff_check(subargs):
        if subargs in (['--version'], ['-V'], ['--help'], ['-h']):
            return True
        if subargs[:1] == ['check']:
            if subargs[1:] in (['--help'], ['-h']):
                return True
            forbidden = {'--fix', '--fix-only', '--unsafe-fixes', '--add-noqa',
                         '--output-file', '-o', '--watch', '-w'}
            return not any(a.split('=', 1)[0] in forbidden for a in subargs[1:])
        if subargs[:1] == ['format']:
            flags = {a.split('=', 1)[0] for a in subargs[1:]}
            return (bool(flags & {'--check', '--diff'})
                    and not (flags & {'--output-file', '-o'}))
        return False

    def _pip_read(subargs):
        if subargs[:1] == ['show']:
            return len(subargs) >= 2 and not any(a.startswith('-') and a not in {'-f', '--files', '-v', '--verbose', '-q', '--quiet'} for a in subargs[1:])
        if subargs[:1] == ['list']:
            return not any(a.startswith('-') and a.split('=', 1)[0] not in {'-o', '--outdated', '-u', '--uptodate', '-e', '--editable', '-l', '--local', '--user', '--format', '-v', '--verbose', '-q', '--quiet', '--not-required'} for a in subargs[1:])
        return False

    if program == 'ruff':
        return _ruff_check(rest)
    if program in {'pip', 'pip3'}:
        return _pip_read(rest)
    if program in {'flake8', 'pyright'}:
        return not any(a.split('=', 1)[0] in {'--output-file', '-o'} for a in rest)
    if program == 'mypy':
        return not any(a.split('=', 1)[0].endswith('-report') or a.split('=', 1)[0] == '--junit-xml' for a in rest)
    if program == 'tsc':
        flags = {a.split('=', 1)[0] for a in rest}
        return '--noEmit' in flags and not (flags & {'--outFile', '--outDir', '--declaration', '--emitDeclarationOnly'})
    if program == 'go':
        if rest == ['version']:
            return True
        return rest[:1] == ['vet'] and not any(a == '-vettool' or a.startswith('-vettool=') for a in rest[1:])
    if program == 'cargo':
        if rest in (['--version'], ['-V']):
            return True
        if rest[:1] in (['check'], ['clippy']):
            return not any(a.split('=', 1)[0] == '--fix' for a in rest[1:])
        return False
    if program in {'node', 'nodejs', 'java', 'javac', 'mvn', 'rustc', 'pytest', 'uv'}:
        return rest in (['-v'], ['-V'], ['--version'], ['-version'])
    if _PYTHON_ANY_RE.fullmatch(program):
        if rest in (['-V'], ['--version']):
            return True
        operands = rest
        while operands and operands[0] in {'-B', '-u', '-I', '-O', '-OO'}:
            operands = operands[1:]
        if operands[:1] != ['-m'] or len(operands) < 2:
            return False
        mod, mod_args = operands[1], operands[2:]
        if mod == 'py_compile':
            return bool(mod_args) and not any(a.startswith('-') and a != '-q' for a in mod_args)
        if mod == 'ruff':
            return _ruff_check(mod_args)
        if mod == 'pip':
            return _pip_read(mod_args)
        if mod == 'flake8':
            return not any(a.split('=', 1)[0] in {'--output-file', '-o'} for a in mod_args)
        if mod == 'mypy':
            return not any(a.split('=', 1)[0].endswith('-report') or a.split('=', 1)[0] == '--junit-xml' for a in mod_args)
    return False


SHELL_PART = re.compile(r"""'[^']*'|"[^"\\$`]*"|&&|\$PWD(?![A-Za-z0-9_])|[a-zA-Z0-9@%_+=:,./~*?\[\] \t-]+|[^\x00-\x7f\s]+""")

def is_test_command(command):
    if not isinstance(command, str) or '\r' in command or '\n' in command or '\x00' in command:
        return False
    start = pos = 0
    while pos < len(command):
        part = SHELL_PART.match(command, pos)
        if part is None:
            return False
        if part.group() == '&&':
            if not test_invocation(_shlex_split(command[start:pos])):
                return False
            start = part.end()
        pos = part.end()
    return test_invocation(_shlex_split(command[start:]))


ASK_PROGRAMS = {
    '.', '!', 'Rscript', 'awk', 'bash', 'builtin', 'bun', 'busybox', 'chgrp', 'chmod', 'chown',
    'command', 'cp', 'curl', 'dash', 'dd', 'deno', 'diskutil', 'doas', 'docker', 'env',
    'eval', 'exec', 'expect', 'find', 'fish', 'gawk', 'gh', 'git-receive-pack',
    'git-send-pack', 'git-shell', 'glab', 'gtimeout', 'hub', 'install', 'jq', 'just',
    'kill', 'killall', 'ksh', 'kubectl', 'launchctl', 'lua', 'luajit', 'make', 'mawk',
    'mkfs', 'mv', 'nawk', 'nc', 'nice', 'node', 'nodejs', 'nohup', 'npm', 'npx',
    'osascript', 'parallel', 'perl', 'php', 'pip', 'pip3', 'pkill', 'pnpm', 'podman',
    'pulumi', 'reboot', 'rm', 'rmdir', 'rsync', 'ruby', 'scp', 'sed', 'setsid', 'sftp',
    'sh', 'shred', 'shutdown', 'socat', 'source', 'ssh', 'su', 'sudo', 'sudoedit',
    'systemctl', 'tclsh', 'tee', 'terraform', 'time', 'timeout', 'tofu', 'truncate',
    'unlink', 'uv', 'watch', 'wget', 'xargs', 'yarn', 'zsh',
}

WORD = re.compile(r'''(?:'[^']*'|"(?:[^"\\$`]|\\[^\r\n$`])*"|\\[()!]|\$PWD(?![A-Za-z0-9_])|[A-Za-z0-9_@%+=:,./~^!*?\[\]-]|[^\x00-\x7f\s])+''')
READ_REDIRECTIONS = ('2>&1', '2>/dev/null')
READ_PROGRAMS = {'basename', 'cat', 'cd', 'cksum', 'cmp', 'comm', 'cut', 'date',
                 'df', 'diff', 'dirname', 'du', 'echo', 'egrep', 'fgrep', 'file',
                 'find', 'grep', 'head', 'hostname', 'id', 'jq', 'ls', 'md5',
                 'md5sum', 'nl', 'printf', 'pwd', 'readlink', 'realpath', 'rg',
                 'sed', 'sha256sum', 'shasum', 'sort', 'stat', 'tail', 'tr',
                 'true', 'uname', 'uniq', 'wc', 'which', 'whoami'}
_RESERVED_QUERY_PROGRAMS = ASK_PROGRAMS | READ_PROGRAMS | {'git'}
_DECIDE_ASK_PROGRAMS = ASK_PROGRAMS | READ_PROGRAMS | {'lark-cli', 'helm'}

def program_name(value):
    if '/' not in value:
        return value
    if os.path.dirname(value) in _STD_BIN_DIRS:
        return os.path.basename(value)
    return ''

def pipeline(command):
    if not isinstance(command, str) or len(command) > 32000 or '\x00' in command:
        raise ValueError('Invalid shell input')
    stages = [([], False)]
    pos = 0
    while pos < len(command):
        if command[pos] in ' \t\n':
            pos += 1
            continue
        if command.startswith('\\\n', pos):
            pos += 2
            continue
        args, redirected = stages[-1]
        redirection = next((r for r in READ_REDIRECTIONS if command.startswith(r, pos)), None)
        if redirection:
            end = pos + len(redirection)
            if not args or redirected or (end < len(command) and command[end] not in ' \t|'):
                raise ValueError('Unsupported redirection')
            stages[-1] = (args, True)
            pos = end
            continue
        if command[pos] == '|':
            if not args:
                raise ValueError('Empty pipeline stage')
            stages.append(([], False))
            pos += 1
            continue
        match = WORD.match(command, pos)
        if match is None or redirected:
            raise ValueError('Unsupported shell syntax')
        raw = match.group()
        if "'" not in raw and '"' not in raw and '\\' not in raw:
            word = raw
            has_glob = '*' in raw or '?' in raw or '[' in raw
        else:
            import shlex
            word = shlex.split(raw)[0]
            has_glob = ('*' in raw or '?' in raw or '[' in raw) and _GLOB_RE.search(_QUOTED_RE.sub('', raw)) is not None
        if has_glob:
            # A glob must not choose the executable or expand into executable/
            # output flags. Path-prefixed globs cannot introduce option words.
            prefix = _GLOB_RE.split(word, maxsplit=1)[0]
            if not args or (program_name(args[0]) not in _PURE_GLOB_OPTIONS
                            and (prefix.startswith('-') or '/' not in prefix)):
                raise ValueError('Ambiguous shell glob')
        args.append(word)
        pos = match.end()
        if pos < len(command) and command[pos] not in ' \t\n|':
            raise ValueError('Unsupported word boundary')
    if not stages[-1][0]:
        raise ValueError('Empty command')
    return stages


def without_comments(command):
    if not isinstance(command, str):
        raise ValueError('Invalid shell input')
    if '#' not in command:
        return command.strip()
    result = []
    pos = 0
    while pos < len(command):
        match = WORD.match(command, pos)
        if match:
            result.append(match.group())
            pos = match.end()
        elif command[pos] == '#' and (pos == 0 or command[pos - 1] in ' \t\n;|&'):
            end = command.find('\n', pos)
            pos = len(command) if end == -1 else end
        else:
            result.append(command[pos])
            pos += 1
    return ''.join(result).strip()


def shell_parts(command, separators=('&&', '||', ';', '\n')):
    """Split only outside literal words; unsupported shell syntax fails closed."""
    if not isinstance(command, str) or len(command) > 32000 or '\x00' in command:
        raise ValueError('Invalid shell input')
    parts = []
    start = pos = 0
    while pos < len(command):
        separator = next((s for s in separators if command.startswith(s, pos)), None)
        if separator:
            part = command[start:pos]
            if separator == '\n' and part.rstrip().endswith('|'):
                pos += 1
                continue
            if not part.strip():
                if separator == '\n':
                    pos += 1
                    start = pos
                    continue
                raise ValueError('Empty command')
            parts.append((part, separator))
            pos += len(separator)
            start = pos
        elif any(command.startswith(r, pos) for r in READ_REDIRECTIONS):
            pos += len(next(r for r in READ_REDIRECTIONS if command.startswith(r, pos)))
        elif command.startswith('\\\n', pos):
            pos += 2
        elif command[pos] in ' \t|\n':
            pos += 1
        else:
            match = WORD.match(command, pos)
            if match is None:
                raise ValueError('Unsupported shell syntax')
            pos = match.end()
    if command[start:].strip():
        parts.append((command[start:], ''))
    elif not parts or parts[-1][1] not in {';', '\n'}:
        raise ValueError('Missing command')
    return parts


def read_options(args, flags='', long_flags=(), values=None):
    """Parse known options, including short bundles and attached values."""
    values = values or {}
    operands = []
    i = 0
    while i < len(args):
        word = args[i]
        if word == '--':
            return operands + args[i + 1:]
        if word == '-' or not word.startswith('-'):
            operands.append(word)
        elif word.startswith('--'):
            name, equal, value = word.partition('=')
            if name in long_flags and not equal:
                pass
            elif name in values:
                if not equal:
                    i += 1
                    if i == len(args):
                        return None
                    value = args[i]
                if not values[name](value):
                    return None
            else:
                return None
        else:
            for offset, flag in enumerate(word[1:], 1):
                name = '-' + flag
                if name in values:
                    value = word[offset + 1:]
                    if not value:
                        i += 1
                        if i == len(args):
                            return None
                        value = args[i]
                    if not values[name](value):
                        return None
                    break
                if flag not in flags:
                    return None
        i += 1
    return operands


GIT_INSPECTIONS = {'status', 'diff', 'log', 'show', 'ls-files', 'ls-tree',
                   'rev-parse', 'rev-list', 'show-ref', 'merge-base', 'describe', 'shortlog',
                   'grep', 'diff-tree', 'blame', 'cat-file', 'branch', 'tag', 'remote', 'worktree',
                   'check-ignore', 'ls-remote'}
GIT_READ_FLAGS = ['--no-pager', '--no-optional-locks']
GIT_GUARDS = GIT_READ_FLAGS + ['-c', 'core.fsmonitor=false',
              '-c', 'log.showSignature=false', '-c', 'format.pretty=medium',
              '-c', 'diff.submodule=short', '-c', 'status.verbose=false',
              '-c', 'log.diffMerges=separate']
GIT_PATCH_COMMANDS = {'diff', 'log', 'show', 'grep', 'blame', 'diff-tree'}
_GIT_GUARD_CONFIGS = frozenset(g for g in GIT_GUARDS if '=' in g)
_GIT_GLOBAL_FLAGS = frozenset({
    '-P', '--no-pager', '--no-optional-locks', '--literal-pathspecs',
    '--glob-pathspecs', '--noglob-pathspecs', '--icase-pathspecs', '--no-replace-objects',
})
_GIT_HAZARDOUS = frozenset({
    '--output', '--ext-diff', '--textconv', '--show-signature',
    '--open-files-in-pager', '--help', '--config-env', '--exec-path',
})
_ANYTHING = lambda value: True
_NUMBER = lambda value: _DIGITS_RE.fullmatch(value) is not None
_COUNT = lambda value: _SIGNED_DIGITS_RE.fullmatch(value) is not None
_COLOR_VALUE = lambda value: value in {'always', 'never', 'auto'}
_GIT_BRANCH_LIST_FLAGS = frozenset({
    '--list', '-l', '--show-current', '--contains', '--no-contains',
    '--merged', '--no-merged', '--points-at',
})
_GIT_BRANCH_LONG_FLAGS = frozenset({
    '--list', '--all', '--remotes', '--verbose', '--show-current', '--no-column', '--no-color',
    '--contains', '--no-contains', '--merged', '--no-merged', '--points-at',
})
_GIT_SIGNATURE_FMT_RE = re.compile(r'%\(\*?signature')
_GIT_BRANCH_VALUES = {
    '--sort': _ANYTHING, '--contains': _ANYTHING, '--no-contains': _ANYTHING,
    '--merged': _ANYTHING, '--no-merged': _ANYTHING, '--points-at': _ANYTHING,
    '--format': lambda value: _GIT_SIGNATURE_FMT_RE.search(value) is None,
}
_GIT_GREP_EXTRAS = frozenset({
    '--cached', '--untracked', '--no-index', '--exclude-standard',
    '--no-exclude-standard', '--full-name', '--no-textconv', '--no-ext-diff',
    '--and', '--or', '--not', '--all-match', '--break',
})
_GIT_LS_FILES_OPTIONS = frozenset({
    '--cached', '--deleted', '--modified', '--others', '--ignored', '--stage',
    '--unmerged', '--killed', '--directory', '--no-empty-directory',
    '--exclude-standard', '--error-unmatch', '--full-name', '--recurse-submodules',
    '--deduplicate', '--eol', '--sparse',
})
_GIT_LS_FILES_VALUES = {
    k: _ANYTHING for k in ('-x', '-X', '--exclude', '--exclude-from',
                           '--exclude-per-directory', '--with-tree', '--format')
}
_GIT_STATUS_UNTRACKED_RE = re.compile(r'-u(?:no|normal|all)')
_GIT_STATUS_RENAME_RE = re.compile(r'-M\d+%?')
_GIT_STATUS_OPTIONS = frozenset({
    '--short', '--branch', '--show-stash', '--ahead-behind', '--no-ahead-behind',
    '--porcelain', '--long', '--null', '--no-verbose', '--no-renames',
    '--untracked-files', '--ignored', '--ignore-submodules', '--column',
    '--no-column', '--find-renames',
})
_GIT_STATUS_VALUES = {
    k: _ANYTHING for k in ('--porcelain', '--untracked-files', '--ignored',
                           '--ignore-submodules', '--column', '--find-renames')
}
_GIT_COMMON_OPTIONS = frozenset('--' + option for option in '''patch no-patch raw patch-with-raw patch-with-stat numstat shortstat
    check summary name-only name-status stat compact-summary binary full-index
    color no-color no-prefix minimal ignore-all-space ignore-space-change
    ignore-space-at-eol ignore-cr-at-eol ignore-blank-lines indent-heuristic
    no-indent-heuristic patience histogram find-renames find-copies break-rewrites
    find-copies-harder no-renames rename-empty follow relative no-relative text
    exit-code quiet no-ext-diff no-textconv cached staged no-index merge-base
    pickaxe-all pickaxe-regex cumulative dirstat dirstat-by-file word-diff
    color-words color-moved abbrev ignore-submodules submodule ita-invisible-in-index
    ita-visible-in-index oneline graph decorate no-decorate all branches tags remotes
    first-parent exclude-first-parent-only no-merges merges reverse date-order ancestry-path
    author-date-order topo-order boundary left-right cherry cherry-pick cherry-mark
    walk-reflogs full-history simplify-merges simplify-by-decoration dense sparse
    remove-empty full-diff no-walk do-walk pretty no-show-signature relative-date
    use-mailmap no-use-mailmap mailmap no-mailmap notes no-notes show-notes source
    regexp-ignore-case extended-regexp fixed-strings perl-regexp all-match invert-grep
    not single-worktree count objects objects-edge disk-usage header parents children
    timestamp bisect bisect-vars bisect-all left-only right-only no-object-names
    verify quiet short symbolic symbolic-full-name abbrev-ref show-toplevel show-prefix
    show-cdup git-dir absolute-git-dir git-common-dir is-inside-work-tree is-inside-git-dir
    is-bare-repository is-shallow-repository show-object-format show-superproject-working-tree
    local-env-vars sq sq-quote default since until end-of-options full-name name-only
    name-status object-only full-tree dereference head heads hash exists exclude-existing
    is-ancestor octopus independent fork-point always long exact-match contains dirty
    broken first-parent exclude untracked objects-edge-aggressive numbered email
    root no-commit-id line-porcelain porcelain incremental score-debug show-stats'''.split())
_GIT_RENAME_RE = re.compile(r'-[MCB]\d+(?:%|/\d+%?)?')


def git_action(args, allowed_config=()):
    """Locate the action without accepting aliases or arbitrary configuration."""
    i = 1
    while i < len(args):
        word = args[i]
        if word in {'-C', '--git-dir', '--work-tree', '--namespace'} and i + 1 < len(args):
            i += 2
        elif word.startswith('-C') and len(word) > 2:
            i += 1
        elif word.startswith(('--git-dir=', '--work-tree=', '--namespace=')):
            i += 1
        elif word in _GIT_GLOBAL_FLAGS:
            i += 1
        elif word == '-c' and i + 1 < len(args) and (args[i + 1] in _GIT_GUARD_CONFIGS or args[i + 1] in allowed_config):
            i += 2
        elif word.startswith('-c') and word[2:] in allowed_config:
            i += 1
        else:
            return i
    return i


def git_pretty(value):
    # %G placeholders verify signatures with an external program. Named custom
    # formats can hide them in config; accept built-ins or explicit format text.
    if '%G' in value:
        return False
    return (value in {'', 'oneline', 'short', 'medium', 'full', 'fuller', 'reference',
                      'email', 'mboxrd', 'raw'} or value.startswith(('format:', 'tformat:'))
            or '%' in value)


_GIT_COMMON_VALUES = {
    '--' + option: _ANYTHING for option in '''unified stat stat-width stat-name-width stat-graph-width stat-count
    dirstat dirstat-by-file abbrev src-prefix dst-prefix line-prefix inter-hunk-context
    output-indicator-new output-indicator-old output-indicator-context break-rewrites
    find-renames find-copies ignore-matching-lines diff-algorithm anchored word-diff
    word-diff-regex color-words color-moved color-moved-ws relative ws-error-highlight
    ignore-submodules rotate-to skip-to find-object diff-filter max-count skip since after
    until before author committer grep grep-reflog min-parents max-parents date decorate
    decorate-refs decorate-refs-exclude branches tags remotes glob exclude exclude-hidden
    exclude-promisor-objects filter missing path-format git-path resolve-git-dir prefix
    default short abbrev-ref output-object-format hash format group max-age min-age
    match candidates dirty broken encoding notes show-notes log-size diff-merges contents'''.split()
}
_GIT_COMMON_VALUES.update({k: _ANYTHING for k in ('-S', '-G', '-O', '-I', '-L', '-X')})
_GIT_COMMON_VALUES.update({k: _NUMBER for k in ('-n', '-U', '-l')})
_GIT_COMMON_VALUES['--color'] = _COLOR_VALUE
_GIT_COMMON_VALUES['--submodule'] = lambda value: value in {'short', 'log'}
_GIT_COMMON_VALUES['--diff-merges'] = lambda value: value in {
    'off', 'none', 'on', 'first-parent', 'separate', 'combined', 'dense-combined',
    '1', 'm', 'c', 'cc',
}
_GIT_COMMON_VALUES['--pretty'] = git_pretty
_GIT_COMMON_VALUES['--format'] = git_pretty
_GIT_COMMON_VALUES['--group'] = lambda value: (
    value in {'author', 'committer'} or value.startswith('trailer:')
    or (value.startswith('format:') and git_pretty(value))
)
_GIT_SHORTLOG_VALUES = {k: v for k, v in _GIT_COMMON_VALUES.items() if k != '-n'}
_GIT_LS_TREE_VALUES = dict(_GIT_COMMON_VALUES, **{'--format': _ANYTHING})


def git_inspection(args):
    action_index = git_action(args)
    if action_index == len(args) or args[action_index] not in GIT_INSPECTIONS:
        return False
    action, rest = args[action_index], args[action_index + 1:]
    before_paths = rest[:rest.index('--')] if '--' in rest else rest
    # Check execution/output switches independently of option values as Git's
    # optional-argument spellings differ across subcommands. Include abbreviations.
    for word in before_paths:
        key = word.partition('=')[0]
        if key.startswith('--') and any(h.startswith(key) for h in _GIT_HAZARDOUS):
            return False
    if action in {'branch', 'tag'}:
        listing = not rest or any(w.split('=', 1)[0] in _GIT_BRANCH_LIST_FLAGS for w in before_paths)
        operands = read_options(rest, 'larv', _GIT_BRANCH_LONG_FLAGS, _GIT_BRANCH_VALUES)
        return operands is not None and (listing or not operands)
    if action == 'worktree':
        return rest[:1] == ['list'] and read_options(rest[1:], 'vz', {'--porcelain', '--verbose'}) == []
    if action == 'remote':
        if rest[:1] == ['get-url']:
            operands = read_options(rest[1:], long_flags={'--all', '--push'})
            return operands is not None and len(operands) == 1
        return read_options(rest, 'v', {'--verbose'}) == []
    if action == 'check-ignore':
        return read_options(rest, 'vqnz', {'--verbose', '--quiet', '--non-matching', '--no-index'}) is not None
    if action == 'ls-remote':
        return read_options(rest, 'htq', {'--heads', '--tags', '--refs', '--quiet',
            '--exit-code', '--symref', '--get-url'}, {'--sort': _ANYTHING}) is not None
    if action == 'cat-file':
        return read_options(rest, 'pets', {'--batch', '--batch-check', '--buffer', '--unordered', '--allow-unknown-type'},
            {'--batch': _ANYTHING, '--batch-check': _ANYTHING}) is not None
    if action == 'grep':
        return read_file_command(['grep'] + [word for word in rest if word not in _GIT_GREP_EXTRAS])
    if action == 'ls-files':
        return read_options(rest, 'zcdmousikvft', _GIT_LS_FILES_OPTIONS, _GIT_LS_FILES_VALUES) is not None
    if action == 'status':
        # Verbose status applies configured textconv drivers and has no
        # --no-textconv switch. Use a separate guarded diff to inspect patches.
        if any(word == '--verbose' or (word.startswith('-') and not word.startswith('--') and 'v' in word)
               for word in before_paths):
            return False
        # These short options take optional attached values, never another command.
        rest = [('--untracked-files=' + word[2:]) if _GIT_STATUS_UNTRACKED_RE.fullmatch(word)
                else ('--find-renames=' + word[2:]) if _GIT_STATUS_RENAME_RE.fullmatch(word) else word
                for word in rest]
        return read_options(rest, 'sbzuM', _GIT_STATUS_OPTIONS, _GIT_STATUS_VALUES) is not None
    # History, revision and patch inspection share the same data-only options.
    # --output, --ext-diff, --textconv, --show-signature and unknown/abbreviated
    # options deliberately have no entry. Everything after -- is a pathspec.
    if action == 'shortlog':
        values = _GIT_SHORTLOG_VALUES
    elif action == 'ls-tree':
        values = _GIT_LS_TREE_VALUES
    else:
        values = _GIT_COMMON_VALUES
    # Numeric history limits and optional rename thresholds are complete tokens.
    normalized = []
    paths = False
    for word in rest:
        if word == '--':
            paths = True
        if not paths and _NEG_DIGITS_RE.fullmatch(word) and action in {'log', 'show', 'rev-list', 'shortlog'}:
            word = '--max-count=' + word[1:]
        elif not paths and _GIT_RENAME_RE.fullmatch(word):
            word = {'M': '--find-renames=', 'C': '--find-copies=', 'B': '--break-rewrites='}[word[1]] + word[2:]
        normalized.append(word)
    return read_options(normalized, 'puWsazbRDCBMmqrcdtvflFienwg', _GIT_COMMON_OPTIONS, values) is not None


_SIMPLE_READ_FLAGS = {'ls': 'ABCFGHILOPRSTUW@abcdefghiklmnopqrstuwx1', 'cat': 'AbEnstTuv', 'wc': 'clmwL'}
_GREP_LONG_FLAGS = frozenset({
    '--files', '--hidden', '--no-ignore', '--no-ignore-vcs', '--no-config',
    '--line-number', '--no-line-number', '--fixed-strings', '--ignore-case',
    '--smart-case', '--invert-match', '--count', '--count-matches',
    '--files-with-matches', '--files-without-match', '--only-matching',
    '--word-regexp', '--line-regexp', '--recursive', '--no-heading',
    '--heading', '--with-filename', '--no-filename', '--quiet', '--text',
    '--null', '--null-data', '--stats',
})
_GREP_VALUES = {
    **{k: _ANYTHING for k in ('-e', '-f', '-g', '-t', '-T', '--regexp', '--file',
                              '--glob', '--iglob', '--type', '--type-not', '--include', '--exclude',
                              '--exclude-dir', '--exclude-from')},
    **{k: _COUNT for k in ('-A', '-B', '-C', '-m', '--after-context',
                           '--before-context', '--context', '--max-count', '--max-depth')},
    '--color': _COLOR_VALUE,
}
_HEAD_TAIL_VALUES = {k: _COUNT for k in ('-n', '-c', '--lines', '--bytes')}
_READ_UTIL_SPECS = {
    'realpath': ('eqmsz', frozenset({'--canonicalize-existing', '--canonicalize-missing', '--no-symlinks', '--quiet'}), {'--relative-to': _ANYTHING, '--relative-base': _ANYTHING}),
    'readlink': ('fnemqs', frozenset({'--canonicalize', '--canonicalize-existing', '--canonicalize-missing', '--no-newline', '--quiet'}), {}),
    'dirname': ('z', frozenset({'--zero'}), {}),
    'basename': ('az', frozenset({'--multiple', '--zero'}), {'-s': _ANYTHING, '--suffix': _ANYTHING}),
    'file': ('bhiILsz', frozenset({'--brief', '--mime', '--mime-type', '--mime-encoding', '--dereference'}), {}),
    'stat': ('Lrtxs', frozenset({'--dereference', '--terse'}), {'-f': _ANYTHING, '-c': _ANYTHING, '--format': _ANYTHING, '--printf': _ANYTHING}),
    'du': ('achkmsxL', frozenset({'--all', '--summarize', '--human-readable', '--total', '--one-file-system'}), {'-d': _COUNT, '--max-depth': _COUNT}),
    'df': ('ahikmPT', frozenset({'--all', '--human-readable', '--inodes', '--portability', '--print-type'}), {}),
    'comm': ('123i', frozenset({'--check-order', '--nocheck-order', '--total'}), {}),
    'diff': ('uUrcqNbBwiEZp', frozenset({'--unified', '--recursive', '--brief', '--ignore-all-space', '--ignore-space-change', '--ignore-blank-lines', '--no-dereference', '--side-by-side'}), {'-U': _COUNT, '--unified': _COUNT, '-x': _ANYTHING, '--exclude': _ANYTHING}),
    'cmp': ('ls', frozenset({'--silent', '--quiet', '--verbose'}), {}),
}
_SED_PRINT_RE = re.compile(r'\s*(?:\d+|\$)(?:,(?:\d+|\$))?p\s*')
_PRINTF_N_RE = re.compile(r'%[-+ #0-9.*]*n')


def read_file_command(args):
    name, rest = program_name(args[0]), args[1:]
    if name == 'helm':
        return helm_inspection(rest)
    if name == 'find':
        return find_inspection(rest)
    if name == 'echo':
        return True
    if name == 'printf':
        # Bash printf -v assigns variables (including PATH), rather than printing.
        if rest[:1] == ['--']:
            rest = rest[1:]
        return (bool(rest) and not rest[0].startswith('-v')
                and _PRINTF_N_RE.search(rest[0]) is None)
    if name in {'true', 'pwd'}:
        return read_options(rest, 'LP' if name == 'pwd' else '') == []
    if name == 'cd':
        operands = read_options(rest, 'LP')
        return operands is not None and len(operands) <= 1
    if name in _SIMPLE_READ_FLAGS:
        return read_options(rest, _SIMPLE_READ_FLAGS[name]) is not None
    if name in {'nl', 'cut', 'tr'}:
        flags = {'nl': 'p', 'cut': 'nsz', 'tr': 'cdsCt'}[name]
        valued = {'nl': ('-b', '-d', '-f', '-h', '-i', '-l', '-n', '-s', '-v', '-w'),
                  'cut': ('-b', '-c', '-d', '-f', '--bytes', '--characters', '--delimiter', '--fields', '--output-delimiter'),
                  'tr': ()}[name]
        return read_options(rest, flags, {'--complement', '--only-delimited', '--zero-terminated'},
                            {k: _ANYTHING for k in valued}) is not None
    if name == 'sort':
        return read_options(rest, 'bcdfghiMnRrsuVz',
            {'--unique', '--reverse', '--numeric-sort', '--human-numeric-sort', '--version-sort',
             '--general-numeric-sort', '--ignore-case', '--stable', '--zero-terminated'},
            {k: _ANYTHING for k in ('-k', '-t', '--key', '--field-separator')}) is not None
    if name == 'uniq':
        operands = read_options(rest, 'cduiz', {'--count', '--repeated', '--unique', '--ignore-case'},
                                {k: _ANYTHING for k in ('-f', '-s', '-w', '--skip-fields', '--skip-chars', '--check-chars')})
        return operands is not None and len(operands) <= 1  # A second operand is an output file.
    if name == 'jq':
        return json_filter(args, files=True)
    if name in {'head', 'tail'}:
        if rest and _NEG_DIGITS_RE.fullmatch(rest[0]):
            rest = rest[1:]
        return read_options(rest, 'qv', values=_HEAD_TAIL_VALUES) is not None
    if name in {'grep', 'egrep', 'fgrep', 'rg'}:
        flags = 'EFGPScilnvrRqwxoHhsaIUVZLbuN' if name == 'rg' else 'EFGPScilnvrRqwxoHhsaIUVzZLbuN'
        return read_options(rest, flags, _GREP_LONG_FLAGS, _GREP_VALUES) is not None
    if name == 'sed':
        # Only numeric line/range printing. No script files, editing, reads,
        # writes, substitutions, or sed's shell execution commands.
        if rest[:1] != ['-n']:
            return False
        rest = rest[1:]
        if rest[:1] == ['-e']:
            rest = rest[1:]
        if not rest or not _SED_PRINT_RE.fullmatch(rest[0]):
            return False
        return read_options(rest[1:]) is not None
    if name == 'which':
        return read_options(rest, 'as') is not None
    if name == 'command':
        return len(rest) >= 2 and rest[0] in {'-v', '-V'} and all(not a.startswith('-') for a in rest[1:])
    if name == 'env':
        return rest == []
    if name in {'whoami', 'hostname'}:
        return read_options(rest, 'fs' if name == 'hostname' else '') == []
    if name == 'uname':
        return read_options(rest, 'amnrsvp') == []
    if name == 'id':
        operands = read_options(rest, 'ugGnrp')
        return operands is not None and len(operands) <= 1
    if name == 'date':
        # Read-only date formatting; never allow setting the system clock (-s/--set).
        if any(a.split('=', 1)[0] in {'-s', '--set'} for a in rest):
            return False
        return read_options(rest, 'uRjI', {'--utc', '--universal', '--iso-8601', '--rfc-email'},
                            {'-r': _ANYTHING, '-f': _ANYTHING, '-d': _ANYTHING, '--date': _ANYTHING,
                             '--reference': _ANYTHING, '--iso-8601': _ANYTHING}) is not None
    if name in {'shasum', 'sha256sum', 'md5', 'md5sum', 'cksum'}:
        flags = {'shasum': 'btcqswU0', 'sha256sum': 'btcw', 'md5': 'pqr', 'md5sum': 'btcw', 'cksum': ''}[name]
        long_flags = {'--binary', '--text', '--check', '--status', '--quiet', '--strict', '--warn'}
        values = {'-a': _ANYTHING, '--algorithm': _ANYTHING} if name == 'shasum' else {}
        return read_options(rest, flags, long_flags, values) is not None
    spec = _READ_UTIL_SPECS.get(name)
    if spec is not None:
        return read_options(rest, spec[0], spec[1], spec[2]) is not None
    if name == 'git':
        return git_inspection(args)
    if name == 'kubectl':
        return kubectl_inspection(rest)
    return False


def helm_inspection(args):
    """Recognize local rendering and read-only release inspection."""
    i = 0
    prefix = []
    while i < len(args):
        word = args[i]
        key = word.split('=', 1)[0]
        if word == '--debug' or key in {'--namespace', '--kube-context', '--kubeconfig'} and '=' in word:
            prefix.append(word)
            i += 1
        elif word in {'-n', '--namespace', '--kube-context', '--kubeconfig'} and i + 1 < len(args):
            prefix.extend(args[i:i + 2])
            i += 2
        elif word.startswith('-n') and len(word) > 2:
            prefix.append(word)
            i += 1
        else:
            break
    if i >= len(args) or args[i] not in {'lint', 'template', 'list', 'ls', 'status'}:
        return False
    action = args[i]
    rest = prefix + args[i + 1:]
    local = lambda value: bool(value) and value != '-' and '://' not in value
    value = lambda item: bool(item) and not item.startswith('-')
    common_values = {'-n': value, '--namespace': value, '--kube-context': value, '--kubeconfig': local}
    common_flags = {'--help', '--debug'}
    if action in {'lint', 'template'}:
        flags = common_flags | {'--quiet', '--strict', '--with-subcharts', '--skip-schema-validation'} if action == 'lint' else (
            common_flags | {'--include-crds', '--skip-crds', '--skip-tests', '--no-hooks', '--is-upgrade',
                            '--hide-notes', '--render-subchart-notes', '--generate-name'})
        values = {**common_values, '-f': local, '--values': local,
                  '--set-file': lambda item: '=' in item and local(item.split('=', 1)[1]),
                  **{key: value for key in ('--set', '--set-string', '--set-json', '--set-literal', '--kube-version')}}
        if action == 'template':
            values.update({key: value for key in ('-a', '--api-versions', '-s', '--show-only', '--name-template')})
        operands = read_options(rest, 'hg' if action == 'template' else 'h', flags, values)
        if operands is None or not all(local(item) for item in operands):
            return False
        if action == 'template':
            # Avoid repository downloads: require an explicitly local chart.
            return (1 <= len(operands) <= 2 and
                    (operands[-1].startswith(('.', '/', '~')) or
                     ('/' not in operands[-1] and operands[-1].endswith('.tgz'))))
        return True
    output = lambda item: item in {'json', 'yaml', 'table'}
    if action in {'list', 'ls'}:
        operands = read_options(rest, 'aAdrhq',
            common_flags | {'--all', '--all-namespaces', '--date', '--deployed', '--failed', '--no-headers',
                            '--pending', '--reverse', '--short', '--superseded', '--uninstalled', '--uninstalling'},
            {**common_values, '-o': output, '--output': output,
             **{key: value for key in ('-f', '--filter', '-l', '--selector', '-m', '--max', '--offset', '--time-format')}})
        return operands == []
    operands = read_options(rest, 'h', common_flags | {'--show-desc', '--show-resources'},
                            {**common_values, '-o': output, '--output': output, '--revision': value})
    return operands is not None and len(operands) == 1


def find_inspection(args):
    """Read-only find expressions; execution and file-output actions have no entry."""
    i = 0
    while i < len(args) and re.fullmatch(r'-[HLPEXdsx]+', args[i]):
        i += 1
    # Paths precede the expression, including BSD's explicit -f path syntax.
    while i < len(args):
        if args[i] == '-f' and i + 1 < len(args):
            i += 2
        elif not args[i].startswith('-') and args[i] not in {'!', '(', ')', ','}:
            i += 1
        else:
            break
    flags = {'-print', '-print0', '-ls', '-quit', '-prune', '-empty', '-nouser',
             '-nogroup', '-readable', '-writable', '-executable', '-true', '-false',
             '-depth', '-xdev', '-mount', '-noleaf', '-follow', '-daystart',
             '-ignore_readdir_race', '-noignore_readdir_race', '-a', '-and',
             '-o', '-or', '-not', '!', '(', ')', ','}
    valued = {'-name', '-iname', '-path', '-ipath', '-wholename', '-iwholename',
              '-regex', '-iregex', '-regextype', '-type', '-xtype', '-maxdepth',
              '-mindepth', '-mtime', '-mmin', '-atime', '-amin', '-ctime', '-cmin',
              '-newer', '-anewer', '-cnewer', '-size', '-perm', '-user', '-group',
              '-uid', '-gid', '-inum', '-links', '-samefile', '-fstype', '-lname',
              '-ilname', '-printf'}
    while i < len(args):
        word = args[i]
        if word in flags:
            i += 1
        elif (word in valued or re.fullmatch(r'-newer[acmB][acmBt]', word)) and i + 1 < len(args):
            i += 2
        else:
            return False
    return True


def kubectl_inspection(args):
    # Read verbs with wildcard resource names/flags. Never permit raw API paths:
    # some streaming endpoints can execute commands even through an HTTP GET.
    valued = {'--context', '--namespace', '-n', '--kubeconfig', '--request-timeout', '-v'}
    flags = {'--all-namespaces', '-A'}
    i = 0
    while i < len(args) and args[i].startswith('-'):
        key, equal, _ = args[i].partition('=')
        if key in valued:
            i += 1 if equal else 2
        elif key in flags and not equal:
            i += 1
        else:
            return False
    if i >= len(args) or args[i] not in {'get', 'describe', 'logs', 'api-resources', 'api-versions', 'version'}:
        return False
    blocked = {'--raw', '--server', '--token', '--username', '--password', '--client-key',
               '--client-certificate', '--certificate-authority', '--profile', '--profile-output',
               '--log-file', '--log-dir', '--logtostderr', '-s'}
    return not any(word.split('=', 1)[0] in blocked or word.startswith('-s')
                   for word in args[i + 1:])


def locale_prefix(args):
    offset = 0
    while offset < len(args) and _LOCALE_ENV_RE.fullmatch(args[offset]):
        offset += 1
    return offset


def linked_worktree(cwd):
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        return False
    ancestor = os.path.realpath(cwd)
    while True:
        marker = os.path.join(ancestor, '.git')
        if os.path.isfile(marker):
            with open(marker, encoding='utf-8', errors='replace') as stream:
                kind, _, target = stream.readline(4096).strip().partition(': ')
            if kind == 'gitdir' and target and os.path.isfile(os.path.join(ancestor, target, 'commondir')):
                return True
        parent = os.path.dirname(ancestor)
        if parent == ancestor:
            break
        ancestor = parent
    return False


def _lazy_worktree(cwd):
    cached = None

    def check():
        nonlocal cached
        if cached is None:
            cached = linked_worktree(cwd)
        return cached

    return check


def read_pipeline(command, rules, scripts=(), *, in_worktree=False):
    stages = pipeline(command)
    first = stages[0][0][locale_prefix(stages[0][0]):]
    # A broad user-defined CLI rule must not accidentally approve a deployment.
    if first and program_name(first[0]) == 'helm' and not helm_inspection(first[1:]):
        return False, None
    if not first or not (read_query(first, rules) or read_file_command(first)
            or json_filter(first) or test_invocation(first) or static_check_command(first)
            or trusted_script(stages[0][0], scripts)
            or routine_command(_shlex_join(first))):
        return False, None
    if any(not (json_filter(args[locale_prefix(args):]) or read_file_command(args[locale_prefix(args):]))
           for args, _ in stages[1:] if args[locale_prefix(args):]):
        return False, None
    if any(not args[locale_prefix(args):] for args, _ in stages):
        return False, None
    # Insert isolation without re-quoting paths or changing shell semantics.
    rewritten = []
    changed = False
    for (part, separator), (args, _) in zip(shell_parts(command, ('|',)), stages):
        offset = locale_prefix(args)
        args = args[offset:]
        name = program_name(args[0])
        addition = ''
        action_index = git_action(args) if name == 'git' else 0
        action = args[action_index] if name == 'git' else ''
        if (_PYTHON3_RE.fullmatch(name) and args[1:2] != ['-I']
                and not test_invocation(args) and not static_check_command(args)
                and not routine_command(_shlex_join(args))):
            addition = ' -I'
        elif name == 'rg' and args[1:2] != ['--no-config']:
            if os.environ.get('RIPGREP_CONFIG_PATH'):
                return False, None
            addition = ' --no-config'
        elif name == 'git' and git_inspection(args):
            # Rev-parse needs no helper-related overrides. In a linked worktree
            # leave other inspections to Claude when our guards use -c.
            if action != 'rev-parse' and (in_worktree() if callable(in_worktree) else in_worktree):
                return False, None
            guards = GIT_READ_FLAGS if action == 'rev-parse' else GIT_GUARDS
            if args[1:1 + len(guards)] != guards:
                addition = ' ' + ' '.join(guards)
        patch_addition = ''
        if action in GIT_PATCH_COMMANDS:
            guards = ['--no-textconv'] if action in {'grep', 'blame'} else ['--no-ext-diff', '--no-textconv']
            if args[action_index + 1:action_index + 1 + len(guards)] != guards:
                patch_addition = ' ' + ' '.join(guards)
        if addition or patch_addition:
            edits = []
            tokens = list(WORD.finditer(part))
            if addition:
                edits.append((tokens[offset].end(), addition))
            if patch_addition:
                edits.append((tokens[offset + action_index].end(), patch_addition))
            for end, insertion in sorted(edits, reverse=True):
                part = part[:end] + insertion + part[end:]
                changed = True
        rewritten.append(part + separator)
    return True, ''.join(rewritten) if changed else None

_JQ_FORBIDDEN_RE = re.compile(r'\b(?:include|import|module|input|inputs|env|ENV|input_filename)\b')

def jq_expression(expression):
    # jq has no shell execution primitive, but modules and extra input sources
    # are excluded. Reject even string literals containing these identifiers.
    return not _JQ_FORBIDDEN_RE.search(expression)

PURE_BUILTINS = {'print', 'len', 'str', 'int', 'float', 'bool', 'list', 'dict',
                 'tuple', 'set', 'sorted', 'enumerate', 'range', 'any', 'all',
                 'sum', 'min', 'max', 'abs', 'round', 'isinstance', 'open'}

DATA_METHODS = {'get', 'items', 'keys', 'values', 'lower', 'upper', 'strip',
                'lstrip', 'rstrip', 'startswith', 'endswith', 'split', 'splitlines',
                'join', 'replace', 'count', 'index', 'read', 'readline', 'readlines',
                'group', 'groups', 'groupdict', 'span', 'start', 'end', 'append'}

RE_FUNCTIONS = {'re.search', 're.match', 're.fullmatch', 're.findall',
                're.finditer', 're.sub', 're.split', 're.compile', 're.escape'}
RE_ATTRS = {'search', 'match', 'fullmatch', 'findall', 'finditer', 'sub',
            'split', 'compile', 'escape', 'IGNORECASE', 'I', 'MULTILINE', 'M',
            'DOTALL', 'S', 'ASCII', 'A'}
_PYTHON_ALLOWED_IMPORTS = frozenset({'json', 'sys', 'os', 're'})
_PYTHON_STORE_BLOCKED = PURE_BUILTINS | _PYTHON_ALLOWED_IMPORTS
_PYTHON_ALLOWED_ATTRS = DATA_METHODS | RE_ATTRS | {'load', 'loads', 'dumps', 'stdin', 'environ'}
_AST_TYPES = None


def _get_ast_types():
    global _AST_TYPES
    if _AST_TYPES is None:
        import ast
        _AST_TYPES = (
            ast.Module, ast.Import, ast.alias, ast.Assign, ast.Expr, ast.Call,
            ast.Name, ast.Load, ast.Store, ast.Attribute, ast.Constant,
            ast.Subscript, ast.Slice, ast.List, ast.Tuple, ast.Dict, ast.Set,
            ast.ListComp, ast.GeneratorExp, ast.DictComp, ast.SetComp,
            ast.comprehension, ast.For, ast.If, ast.IfExp, ast.Compare,
            ast.BoolOp, ast.UnaryOp, ast.BinOp, ast.And, ast.Or, ast.Not,
            ast.UAdd, ast.USub, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
            ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In,
            ast.NotIn, ast.Is, ast.IsNot, ast.keyword, ast.JoinedStr,
            ast.FormattedValue, ast.With, ast.withitem,
        )
    return _AST_TYPES


def dotted(node):
    import ast
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return dotted(node.value) + '.' + node.attr
    return ''

def python_filter(source):
    import ast
    ast_types = _get_ast_types()
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast_types):
            return False
        if isinstance(node, ast.Import) and any(a.name not in _PYTHON_ALLOWED_IMPORTS or a.asname for a in node.names):
            return False
        if isinstance(node, ast.Name):
            if node.id.startswith('_'):
                return False
            if isinstance(node.ctx, ast.Store) and node.id in _PYTHON_STORE_BLOCKED:
                return False
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            return False
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and dotted(node.value).split('.')[0] in _PYTHON_ALLOWED_IMPORTS:
            return False
        if isinstance(node, ast.Attribute) and node.attr not in _PYTHON_ALLOWED_ATTRS:
            return False
        if not isinstance(node, ast.Call):
            continue
        keywords = {k.arg for k in node.keywords}
        if None in keywords:
            return False
        name = dotted(node.func)
        if name == 'open':
            mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == 'mode'), ast.Constant('r'))
            if (not 1 <= len(node.args) <= 2 or keywords - {'mode', 'encoding', 'errors', 'newline'}
                    or not isinstance(mode, ast.Constant) or mode.value not in {'r', 'rt', 'rb'}):
                return False
        elif name == 'json.load':
            if len(node.args) != 1 or keywords:
                return False
        elif name == 'json.loads':
            if len(node.args) != 1 or keywords:
                return False
        elif name == 'json.dumps':
            if len(node.args) != 1 or keywords - {'indent', 'sort_keys', 'ensure_ascii', 'separators'}:
                return False
        elif name == 'sys.stdin.read':
            if node.args or keywords:
                return False
        elif name in RE_FUNCTIONS:
            if keywords - {'flags', 'count', 'maxsplit'}:
                return False
        elif isinstance(node.func, ast.Name):
            if name not in PURE_BUILTINS or (name == 'print' and keywords - {'sep', 'end'}):
                return False
        elif isinstance(node.func, ast.Attribute) and node.func.attr in DATA_METHODS:
            pass
        else:
            return False
    return True

def json_filter(args, files=False):
    name = program_name(args[0])
    rest = args[1:]
    if _PYTHON3_RE.fullmatch(name):
        if rest[:1] == ['-I']:
            rest = rest[1:]
        return len(rest) == 2 and rest[0] == '-c' and python_filter(rest[1])
    if name != 'jq':
        return False
    while rest and rest[0].startswith('-'):
        flag = rest.pop(0)
        if flag in {'--raw-output', '--compact-output', '--exit-status', '--sort-keys', '--slurp', '--monochrome-output', '--null-input', '--raw-input', '--join-output'} or re.fullmatch(r'-[rceSMasnRj]+', flag):
            continue
        if flag in ({'--arg', '--argjson', '--rawfile', '--slurpfile'} if files else {'--arg', '--argjson'}) and len(rest) >= 2:
            rest = rest[2:]
            continue
        return False
    if files and '--' in rest:
        boundary = rest.index('--')
        return boundary == 1 and jq_expression(rest[0])
    return bool(rest) and jq_expression(rest[0]) and (len(rest) == 1 or (files and all(not a.startswith('-') for a in rest[1:])))


_SHA256_RE = re.compile(r'[0-9a-f]{64}')
_DENY_WORD_RE = re.compile(r'[A-Za-z0-9_+-]+')
_PREFIX_WORD_RE = re.compile(r'[A-Za-z0-9_+.-]+')
_OPTION_NAME_RE = re.compile(r'--?[A-Za-z][A-Za-z0-9-]*')
_QUERY_REQUIRED_KEYS = frozenset({'prefix', 'flags', 'value_options', 'max_positionals'})
_QUERY_OPTIONAL_KEYS = frozenset({'arguments', 'deny_words'})
_SCRIPT_KEYS = frozenset({'path', 'sha256', 'actions'})
_SCRIPT_ACTIONS = frozenset({'plan', 'check', 'status', 'inspect'})


def load_policy():
    """Load and validate user-owned CLI and reviewed-script declarations once."""
    path = os.path.join(os.path.expanduser('~'), '.config', 'ai-workbench', 'claude-confirm.json')
    try:
        with open(path) as stream:
            if os.fstat(stream.fileno()).st_size > 65536:
                raise ValueError('Read-query policy is too large')
            raw = stream.read(65537)
    except (FileNotFoundError, NotADirectoryError):
        return [], []
    if len(raw) > 65536:
        raise ValueError('Read-query policy is too large')
    data = json.loads(raw)
    if (not isinstance(data, dict) or set(data) not in ({'version', 'queries'}, {'version', 'queries', 'scripts'})
            or data['version'] != 1):
        raise ValueError('Expected a version 1 read-query policy')
    scripts = data.get('scripts', [])
    if not isinstance(scripts, list):
        raise ValueError('scripts must be a list')
    for script in scripts:
        if (not isinstance(script, dict) or set(script) != _SCRIPT_KEYS
                or not isinstance(script['path'], str) or not os.path.isabs(script['path'])
                or not isinstance(script['sha256'], str) or not _SHA256_RE.fullmatch(script['sha256'])
                or not isinstance(script['actions'], list) or not script['actions']
                or any(a not in _SCRIPT_ACTIONS for a in script['actions'])):
            raise ValueError('Invalid reviewed script declaration')
    rules = data['queries']
    if not isinstance(rules, list):
        raise ValueError('queries must be a list')
    for rule in rules:
        if (not isinstance(rule, dict) or not _QUERY_REQUIRED_KEYS <= set(rule)
                or set(rule) - _QUERY_REQUIRED_KEYS - _QUERY_OPTIONAL_KEYS):
            raise ValueError('Invalid query declaration')
        if 'arguments' in rule and rule['arguments'] != '*':
            raise ValueError('arguments must be the literal wildcard *')
        for key in ('prefix', 'flags', 'value_options'):
            if not isinstance(rule[key], list) or not all(isinstance(s, str) and s for s in rule[key]):
                raise ValueError('Expected lists of literal words')
        prefix = rule['prefix']
        if 'deny_words' in rule and (rule.get('arguments') != '*' or not isinstance(rule['deny_words'], list)
                or not rule['deny_words'] or any(not isinstance(w, str) or not _DENY_WORD_RE.fullmatch(w)
                                                 for w in rule['deny_words'])):
            raise ValueError('deny_words must list literal command words for a wildcard query')
        if not prefix or not all(_PREFIX_WORD_RE.fullmatch(s) for s in prefix):
            raise ValueError('Expected a literal command prefix')
        if prefix[0] in _RESERVED_QUERY_PROGRAMS or _PYTHON_ANY_RE.fullmatch(prefix[0]):
            raise ValueError('Execution wrappers cannot be declared read-only')
        options = rule['flags'] + rule['value_options']
        if any(not _OPTION_NAME_RE.fullmatch(s) for s in options) or len(options) != len(set(options)):
            raise ValueError('Options must be unique flag names')
        if type(rule['max_positionals']) is not int or not 0 <= rule['max_positionals'] <= 10:
            raise ValueError('Invalid positional argument bound')
    return rules, scripts


def query_policy():
    """Load user-owned CLI declarations; no executable code is loaded."""
    return load_policy()[0]


def script_policy():
    return load_policy()[1]


def trusted_script(args, scripts):
    if not scripts:
        return None
    environment = {}
    while args and _LOCALE_ENV_RE.fullmatch(args[0]):
        key, value = args[0].split('=', 1)
        environment[key] = value
        args = args[1:]
    if not args or not _PYTHON3_RE.fullmatch(program_name(args[0])):
        return None
    interpreter = args[0]
    args = args[1:]
    if args[:1] == ['-I']:
        args = args[1:]
    if len(args) < 2 or not os.path.isabs(args[0]):
        return None
    import fnmatch
    path = os.path.realpath(args[0])
    for rule in scripts:
        patterns = {rule['path']}
        if not _GLOB_RE.search(rule['path']):
            patterns.add(os.path.realpath(rule['path']))
        if not any(fnmatch.fnmatchcase(candidate, pattern) for candidate in {path, args[0]}
                   for pattern in patterns) or args[1] not in rule['actions']:
            continue
        if any(a.split('=', 1)[0] in {'--apply', '--force', '--execute', '--config', '--namespace'} for a in args[2:]):
            return None
        if not os.path.isfile(path):
            return None
        import hashlib
        with open(path, 'rb') as stream:
            digest = hashlib.sha256(stream.read()).hexdigest()
        if digest != rule['sha256']:
            return None
        return {'python': interpreter, 'argv': [path, *args[1:]],
                'sha256': rule['sha256'], 'env': environment}
    return None


REPORT_CHAIN = re.compile(r'''\A\s*(?P<producer>[^;\n<>]+?)\s*>\s*(?P<output>[^;\n]+?)\s*;\s*
    (?P<rc>[A-Za-z_][A-Za-z0-9_]*)=\$\?\s*;\s*
    (?P<env>[A-Za-z_][A-Za-z0-9_]*)="\$(?P=rc)"\s+
    (?P<python>[A-Za-z0-9_./-]+)\s+-\s+<<\s*'(?P<tag>[A-Za-z_][A-Za-z0-9_]*)'\s*\n
    (?P<body>[\s\S]*?)\n(?P=tag)\s*\Z''', re.X)


def report_chain(command, scripts):
    """Recognize a reviewed plan -> temporary JSON -> read-only summary flow."""
    if not scripts or not isinstance(command, str) or '<<' not in command:
        return None
    match = REPORT_CHAIN.fullmatch(command)
    if not match or match['tag'] in match['body'].splitlines():
        return None
    if not _PYTHON3_RE.fullmatch(program_name(match['python'])) or not python_filter(match['body']):
        return None
    producer = pipeline(match['producer'])
    if len(producer) != 1 or producer[0][1]:
        return None
    approved = trusted_script(producer[0][0], scripts)
    import shlex
    output = shlex.split(match['output'])
    if not approved or len(output) != 1 or not WORD.fullmatch(match['output'].strip()):
        return None
    output_path = output[0]
    if not os.path.isabs(output_path) or os.path.splitext(os.path.basename(output_path))[1] != '.json':
        return None
    import stat
    import tempfile
    parent = os.path.realpath(os.path.dirname(output_path))
    if parent not in {os.path.realpath('/tmp'), os.path.realpath(tempfile.gettempdir())}:
        return None
    target = os.path.join(parent, os.path.basename(output_path))
    if os.path.exists(target) or os.path.islink(target):
        info = os.lstat(target)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            return None
    spec = dict(approved, output=target,
                summary=[match['python'], '-I', '-c', match['body']], rc_env=match['env'])
    # Execute argv directly, bind the exit status, and create the report without
    # following symlinks or truncating an unowned/hard-linked file. No shell eval.
    driver = '''import hashlib,json,os,stat,subprocess,sys
s=json.loads(SPEC)
assert hashlib.sha256(open(s['argv'][0],'rb').read()).hexdigest()==s['sha256'], 'Reviewed script changed'
fd=os.open(s['output'],os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
info=os.fstat(fd)
assert stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_nlink==1, 'Unsafe report target'
os.ftruncate(fd,0)
with os.fdopen(fd,'w') as report:
 result=subprocess.run([s['python'],'-I',*s['argv']],stdout=report,env=dict(os.environ,**s['env']))
env=dict(os.environ)
env[s['rc_env']]=str(result.returncode if result.returncode>=0 else 128-result.returncode)
sys.exit(subprocess.run(s['summary'],stdin=subprocess.DEVNULL,env=env).returncode)
'''.replace('SPEC', repr(json.dumps(spec)))
    return shlex.join([sys.executable, '-I', '-c', driver])


_NOTIFY_WORDS = frozenset({'comment', 'comments', 'message', 'messages', 'reply', 'replies'})
_WILDCARD_BLOCKED_OPTIONS = frozenset({
    '--output', '--out', '--output-file', '--write', '--write-back',
    '--in-place', '--exec', '--command', '--shell', '--pre', '--yes',
    '--force', '--method', '--http-method', '--request', '--params',
    '--set', '--data', '--body', '-o', '-i', '-y', '-X', '-P',
    '--url', '--base-url', '--endpoint', '--proxy', '--api-url',
    '--token', '--access-token', '--api-key', '--auth-token', '--authorization',
    '--edit', '--delete', '--remove', '--update', '--patch', '--apply', '--execute',
    '--run', '--deploy', '--submit', '--commit', '--push', '--replace',
})


def read_query(args, rules):
    if not rules:
        return False
    words = [program_name(args[0])] + args[1:]
    for rule in rules:
        prefix = rule['prefix']
        if words[0] != prefix[0]:
            continue
        flags = set(rule['flags'])
        valued = set(rule['value_options'])
        i = 1
        before = []
        matched = True
        for expected in prefix[1:]:
            while i < len(words) and words[i].split('=', 1)[0] in flags | valued:
                key, equal, _ = words[i].partition('=')
                before.append(words[i])
                i += 1
                if key in valued and not equal:
                    if i == len(words):
                        matched = False
                        break
                    before.append(words[i])
                    i += 1
            if not matched or i == len(words) or words[i] != expected:
                matched = False
                break
            i += 1
        if not matched:
            continue
        rest = before + words[i:]
        wildcard = rule.get('arguments') == '*'
        if wildcard:
            denied = {w.lower().lstrip('+') for w in rule.get('deny_words', [])}
            literal_words = [w.lower().split('=', 1)[0].lstrip('-+') for w in rest]
            if denied.intersection(literal_words):
                return False
            # Mentions in comment or message operations can notify a person.
            if any(w in _NOTIFY_WORDS for w in literal_words) and any('@' in w for w in rest):
                return False
            for word in rest:
                if word == '--':
                    break
                key = word.split('=', 1)[0]
                if key not in flags | valued and (key in _WILDCARD_BLOCKED_OPTIONS or
                        (key.startswith('--') and any(b.startswith(key) for b in _WILDCARD_BLOCKED_OPTIONS))):
                    return False
        positions = rule['max_positionals']
        i = 0
        while i < len(rest):
            key, equal, value = rest[i].partition('=')
            if key in flags and not equal:
                i += 1
                continue
            if key in valued:
                if not equal:
                    i += 1
                    if i == len(rest):
                        return False
                    value = rest[i]
                if value.startswith('-') and not re.fullmatch(r'-\d+', value):
                    return False
                if key in {'--jq', '-q'} and not jq_expression(value):
                    return False
            elif wildcard:
                pass
            elif not rest[i].startswith('-') and positions:
                positions -= 1
            else:
                return False
            i += 1
        return True
    return False


def git_fetch(args):
    """Recognize ordinary fetches, leaving overrides to the client's permissions."""
    index = git_action(args, {'gc.auto=0'})
    if index >= len(args) or args[index] != 'fetch':
        return False
    positive = lambda value: bool(re.fullmatch(r'[1-9][0-9]*', value))
    operands = read_options(args[index + 1:], 'vqant46', {
        '--all', '--append', '--atomic', '--tags', '--no-tags', '--verbose', '--quiet',
        '--progress', '--dry-run', '--ipv4', '--ipv6', '--unshallow',
        '--no-recurse-submodules', '--no-auto-maintenance', '--no-auto-gc',
    }, {'--depth': positive, '--deepen': positive, '--jobs': positive, '-j': positive})
    return operands is not None and all(value and not value.startswith(('-', '+')) for value in operands)


def git_creation(args):
    """Recognize branch/worktree creation without force or replacement options."""
    index = git_action(args, {'gc.auto=0'})
    if index >= len(args):
        return False
    action, rest = args[index], args[index + 1:]
    literal = lambda value: bool(value) and not value.startswith('-')
    flags = {'--quiet', '--track', '--no-track'}
    values = {'--track': lambda value: value in {'direct', 'inherit'}}
    branches = []

    def branch(value):
        branches.append(value)
        return len(branches) == 1 and literal(value)

    if action == 'branch':
        operands = read_options(rest, 'qt', flags | {'--create-reflog'}, values)
        minimum, maximum = 1, 2
    elif action in {'switch', 'checkout'}:
        values['-c' if action == 'switch' else '-b'] = branch
        if action == 'switch':
            values['--create'] = branch
        operands = read_options(rest, 'qt' if action == 'switch' else 'qtl',
                                flags | {'--no-guess', '--progress', '--no-progress'}, values)
        if len(branches) != 1:
            return False
        minimum, maximum = 0, 1
    elif action == 'worktree' and rest[:1] == ['add']:
        operands = read_options(rest[1:], 'dq',
            flags | {'--detach', '--checkout', '--no-checkout', '--lock', '--guess-remote'},
            values | {'-b': branch, '--reason': literal})
        minimum, maximum = 1, 2
    else:
        return False
    return (operands is not None and minimum <= len(operands) <= maximum
            and all(literal(value) for value in operands))


def routine_command(command):
    """Approve ordinary Git development or direct script calls, not shell wrappers.

    Script contents are not inspected. A script can perform any operation.
    """
    try:
        parts = shell_parts(command)
        if len(parts) != 1 or parts[0][1]:
            return False
        stages = pipeline(parts[0][0])
        if len(stages) != 1 or stages[0][1]:
            return False
        args = stages[0][0]
        args = args[locale_prefix(args):]
        if not args:
            return False
        name = program_name(args[0])
        if name == 'git':
            if git_fetch(args) or git_creation(args):
                return True
            i = git_action(args)
            if i >= len(args) or args[i] != 'push':
                return False
            # Deleting a remote ref remains an explicit destructive operation.
            return not any(a in {'-d', '--delete', '--mirror', '--prune'} or a.startswith('--delete=')
                           or (a.startswith('--') and len(a) > 2 and any(
                               flag.startswith(a.split('=', 1)[0]) for flag in ('--delete', '--mirror', '--prune')))
                           or (a.startswith('-') and not a.startswith('--') and 'd' in a[1:])
                           or (':' in a and a.split(':', 1)[0].lstrip('+') == '')
                           for a in args[i + 1:])
        if args[:2] == ['uv', 'run']:
            args = args[2:]
            while args and args[0] in {'--offline', '--no-sync', '--frozen', '--no-env-file'}:
                args = args[1:]
            if not args:
                return False
            name = program_name(args[0])
        if not (_PYTHON3_RE.fullmatch(name)
                or name in {'node', 'nodejs', 'bash', 'sh', 'zsh'}):
            return False
        rest = args[1:]
        if name.startswith('python'):
            while rest and rest[0] in {'-B', '-u', '-I', '-O', '-OO'}:
                rest = rest[1:]
        if rest[:1] == ['--']:
            rest = rest[1:]
        return bool(rest) and not rest[0].startswith('-') and bool(_SCRIPT_EXT_RE.search(rest[0]))
    except (ValueError, IndexError):
        return False


_SCRIPT_EXT_RE = re.compile(r'\.(?:py|js|mjs|cjs|sh)$')
SSH_SAFE_OPTIONS = {
    'batchmode': r'(?:yes|no)',
    'connecttimeout': r'[1-9][0-9]*',
    'stricthostkeychecking': r'(?:yes|no|accept-new)',
    'serveraliveinterval': r'[0-9]+',
    'serveralivecountmax': r'[1-9][0-9]*',
    'connectionattempts': r'[1-9][0-9]*',
    'numberofpasswordprompts': r'[0-9]+',
    'loglevel': r'(?:QUIET|FATAL|ERROR|INFO|VERBOSE)',
    'forwardagent': r'no',
    'forwardx11': r'no',
}


def safe_ssh_option(spec):
    if '=' not in spec:
        return False
    key, value = spec.split('=', 1)
    pattern = SSH_SAFE_OPTIONS.get(key.lower())
    return pattern is not None and re.fullmatch(pattern, value, re.IGNORECASE if key.lower() == 'loglevel' else 0) is not None


def ssh_command(command, rules, scripts):
    """Apply the same decisions to a direct SSH remote shell command."""
    if not isinstance(command, str) or ('ssh' not in command and "'" not in command and '"' not in command and '\\' not in command):
        return None
    try:
        parts = shell_parts(command)
        if len(parts) != 1 or parts[0][1]:
            return None
        stages = pipeline(parts[0][0])
        args = stages[0][0]
        if not args or program_name(args[0]) != 'ssh':
            return None
        i = 1
        while i < len(args) and args[i].startswith('-'):
            if args[i] in {'-p', '-l', '-i'} and i + 1 < len(args):
                i += 2
            elif args[i] == '-o' and i + 1 < len(args):
                if not safe_ssh_option(args[i + 1]):
                    return 'ask', None
                i += 2
            elif args[i].startswith('-o') and len(args[i]) > 2:
                if not safe_ssh_option(args[i][2:]):
                    return 'ask', None
                i += 1
            elif args[i] in {'-T', '-t', '-q', '-n', '-4', '-6'}:
                i += 1
            else:
                return 'ask', None
        if i + 1 >= len(args):
            return 'ask', None
        # ssh joins command arguments with spaces before passing them to the
        # remote shell. Preserve that meaning in the checked remote command.
        prefix, remote = args[:i + 1], ' '.join(args[i + 1:])
        if re.match(r'\s*(?:/usr/bin/|/bin/)?ssh(?:\s|$)', remote):
            return 'ask', None
        decision, updated = decide(remote, rules, scripts, allow_ssh=False)
        if decision != 'allow':
            return 'ask', None
        pipe_parts = shell_parts(parts[0][0], ('|',))
        first_raw = pipe_parts[0][0].rstrip()
        redir = next((r for r in READ_REDIRECTIONS if first_raw.endswith(r)), '')
        rewritten = _shlex_join(prefix) + ' ' + _shlex_quote(updated or remote)
        if redir:
            rewritten += ' ' + redir
        if len(stages) > 1:
            if any(not args[locale_prefix(args):] for args, _ in stages[1:]):
                return 'ask', None
            if any(not (json_filter(args[locale_prefix(args):]) or read_file_command(args[locale_prefix(args):]))
                   for args, _ in stages[1:]):
                return 'ask', None
            tail_raw = ''.join(p + sep for p, sep in pipe_parts[1:])
            tail_ok, tail_rewritten = read_pipeline(tail_raw, rules, scripts)
            if not tail_ok:
                return 'ask', None
            rewritten += ' | ' + (tail_rewritten or tail_raw).lstrip()
        return 'allow', rewritten
    except (ValueError, IndexError):
        return None


def literal_loop_body(body, variable, value):
    """Replace only this loop variable outside single-quoted shell literals."""
    out = []
    quote = None
    pos = 0
    while pos < len(body):
        char = body[pos]
        if char == "'" and quote != '"':
            quote = None if quote == "'" else "'"
        elif char == '"' and quote != "'":
            quote = None if quote == '"' else '"'
        elif char == '\\' and quote != "'":
            if pos + 1 == len(body):
                raise ValueError('Incomplete escape')
            out.append(body[pos:pos + 2])
            pos += 2
            continue
        elif char == '#' and quote is None:
            raise ValueError('Comments in loop bodies are unsupported')
        elif char == '$' and quote != "'":
            match = re.match(r'\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))', body[pos:])
            if not match or (match.group(1) or match.group(2)) != variable:
                raise ValueError('Unsupported variable expansion')
            out.append(value)
            pos += match.end()
            continue
        out.append(char)
        pos += 1
    if quote:
        raise ValueError('Unclosed quote')
    return ''.join(out)


_FOR_LOOP_RE = re.compile(
    r'\s*(?:(?P<prefix>.*?)\s*&&\s*)?for[ \t]+(?P<var>[a-z][a-z0-9_]{0,31})'
    r'[ \t]+in[ \t]+(?P<items>[^;\n]+?)[ \t]*;[ \t\n]*do[ \t\n]+'
    r'(?P<body>.*?);[ \t\n]*done[ \t]*;?[ \t]*', re.S)
_FOR_WORD = r'''(?:[A-Za-z0-9_./:+-]+|'[A-Za-z0-9_./:+-]+'|"[A-Za-z0-9_./:+-]+")'''
_FOR_ITEMS_RE = re.compile(_FOR_WORD + r'(?:[ \t]+' + _FOR_WORD + r')*')


def literal_for_loop(command, rules, scripts, *, in_worktree):
    """Rewrite bounded literal loops after checking every expanded iteration."""
    if (not isinstance(command, str) or len(command) > 32000 or '\x00' in command
            or 'for' not in command or 'done' not in command):
        return None
    match = _FOR_LOOP_RE.fullmatch(command)
    if not match:
        return None
    if match.group('body').rstrip().endswith(';'):
        return 'ask', None
    items = match.group('items')
    if not _FOR_ITEMS_RE.fullmatch(items.strip()):
        return 'ask', None
    import shlex
    values = shlex.split(items)
    if not 1 <= len(values) <= 32:
        return 'ask', None
    prefix = match.group('prefix')
    if prefix:
        decision, updated = decide(prefix, rules, scripts, allow_loop=False, in_worktree=in_worktree)
        if decision != 'allow':
            return 'ask', None
        prefix = (updated or prefix).strip() + ' && '
    else:
        prefix = ''
    branches = []
    try:
        for value in values:
            body = literal_loop_body(match.group('body'), match.group('var'), value)
            decision, updated = decide(body, rules, scripts, allow_loop=False, in_worktree=in_worktree)
            if decision != 'allow':
                return 'ask', None
            branches.append(shlex.quote(value) + ') ' + (updated or body).strip() + ' ;;')
    except (ValueError, IndexError):
        return 'ask', None
    rewritten = (prefix + 'for ' + match.group('var') + ' in ' + items.strip()
                 + '; do case "$' + match.group('var') + '" in '
                 + ' '.join(branches) + ' esac; done')
    return ('allow', rewritten) if len(rewritten) <= 32000 else ('ask', None)


def decide(command, rules, scripts=(), allow_ssh=True, allow_loop=True, *, in_worktree=False):
    original = command
    if allow_loop:
        loop = literal_for_loop(command, rules, scripts, in_worktree=in_worktree)
        if loop is not None:
            return loop
    try:
        report = report_chain(command, scripts)
        if report is not None:
            return 'allow', report
        command = without_comments(command)
    except ValueError:
        return 'ask', None
    if allow_ssh:
        ssh = ssh_command(command, rules, scripts)
        if ssh is not None:
            return ssh
    if routine_command(command):
        return 'allow', command if command != original else None
    if is_test_command(command):
        return 'allow', command if command != original else None
    try:
        parts = shell_parts(command)
        checked = [read_pipeline(part, rules, scripts, in_worktree=in_worktree) for part, _ in parts]
        if all(allowed for allowed, _ in checked):
            updated = ''.join((replacement if replacement is not None else part) + separator
                              for (part, separator), (_, replacement) in zip(parts, checked))
            return 'allow', updated if updated != original else None
        if len(parts) > 1 or parts[0][1]:
            return 'ask', None
        stages = pipeline(command)
    except ValueError:
        return 'ask', None
    if len(stages) > 1:
        return 'ask', None
    args = stages[0][0]
    name = program_name(args[0])
    if name == 'git':
        if len(args) > 1 and args[1] in {'add', 'commit', 'fetch'}:
            if not any(a.startswith(('--output', '--ext-diff', '--exec-path', '--amend')) for a in args[2:]):
                return None, None
        return 'ask', None
    query_programs = {rule['prefix'][0] for rule in rules} if rules else ()
    if (not name or '=' in args[0] or name in _DECIDE_ASK_PROGRAMS
            or name in query_programs or _PYTHON_ANY_RE.fullmatch(name)):
        return 'ask', None
    return None, None


def open_timing_log():
    import stat
    try:
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
        owner = os.getuid()
        state_dir = os.environ.get('XDG_STATE_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'state')
        log_dir = os.path.join(state_dir, 'ai-workbench')
        os.makedirs(log_dir, mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(log_dir, 'claude-confirm-timing.jsonl'), flags, 0o600)
    except (AttributeError, OSError, RuntimeError, ValueError):
        return None

    try:
        info = os.fstat(fd)
        if (stat.S_ISREG(info.st_mode) and info.st_uid == owner and info.st_nlink == 1
                and not info.st_mode & 0o077):
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def run_hook():
    if os.environ.get('AIWB_CLAUDE_CONFIRM_TIMING') != '1' or sys.argv[1:] == ['--check-policy']:
        return main()

    import time
    started_ns = time.monotonic_ns()
    started_unix_ns = time.time_ns()
    fd = open_timing_log()
    if fd is None:
        return main()

    def record(stage, *, started=False):
        now_ns = started_ns if started else time.monotonic_ns()
        row = {
            'pid': os.getpid(),
            'ppid': os.getppid(),
            'stage': stage,
            'time_unix_ns': started_unix_ns if started else time.time_ns(),
            'elapsed_ms': round((now_ns - started_ns) / 1_000_000, 3),
        }
        try:
            os.write(fd, (json.dumps(row, separators=(',', ':')) + '\n').encode('ascii'))
        except OSError:
            pass

    try:
        record('process_start', started=True)
        return main(record)
    finally:
        record('exit')
        os.close(fd)


def main(timing=None):
    if sys.argv[1:] == ['--check-policy']:
        try:
            load_policy()
        except (OSError, ValueError, TypeError):
            print('Invalid read-query policy', file=sys.stderr)
            return 1
        print('Read-query policy valid')
        return 0
    updated = None
    try:
        if timing is not None:
            timing('stdin_wait')
        raw_event = sys.stdin.read()
        if timing is not None:
            timing('stdin_read')
        event = json.loads(raw_event)
        tool = event.get('tool_name')
        if tool != 'Bash':
            return 0
        rules, scripts = load_policy()
        decision, updated = decide(event.get('tool_input', {}).get('command'), rules, scripts,
                                   in_worktree=_lazy_worktree(event.get('cwd')))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return 0
    # The hook only grants known approvals; Claude handles all other decisions.
    if decision != 'allow':
        return 0
    result = {'hookEventName': 'PreToolUse', 'permissionDecision': decision,
              'permissionDecisionReason': 'Recognized test, read-only inspection, or configured query with filters.'}
    if updated is not None:
        result['updatedInput'] = dict(event['tool_input'], command=updated)
    output = json.dumps({'hookSpecificOutput': result}, ensure_ascii=False)
    if timing is not None:
        timing('result_write_start')
    print(output)
    if timing is not None:
        try:
            sys.stdout.flush()
        except OSError:
            pass
        else:
            timing('result_written')
    return 0


if __name__ == '__main__':
    sys.exit(run_hook())
