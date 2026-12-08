#!/usr/bin/env python3
"""Run the environment suites used by CI."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    tests = Path(__file__).resolve().parent
    suites = [(tests, ['regression.py'])]
    if sys.version_info >= (3, 11):
        suites.extend([
            (tests, ['test_project_context_render.py']),
            (tests, ['test_project_context_boundaries.py']),
            (tests, ['-m', 'unittest', 'test_botmux_context', 'test_cli_context', 'test_native_worktree']),
        ])
    else:
        suites.append((tests.parent, [
            '-c',
            'import project_context; assert project_context.load_toml_parser() is None; '
            'print("No TOML parser check passed")',
        ]))

    with tempfile.TemporaryDirectory(prefix='aiwb-environment-checks-') as directory:
        home = Path(directory).resolve()
        env = dict(
            os.environ,
            HOME=str(home),
            CODEX_HOME=str(home / '.codex'),
            TRAE_HOME=str(home / '.trae'),
            XDG_CONFIG_HOME=str(home / '.config'),
            XDG_DATA_HOME=str(home / '.local/share'),
            XDG_STATE_HOME=str(home / '.local/state'),
            GIT_CONFIG_GLOBAL=str(home / '.gitconfig'),
            PYTHONDONTWRITEBYTECODE='1',
        )
        for cwd, args in suites:
            print('Running ' + ' '.join(args), flush=True)
            result = subprocess.run([sys.executable, *args], cwd=cwd, env=env)
            if result.returncode:
                return result.returncode
    return 0


if __name__ == '__main__':
    sys.exit(main())
