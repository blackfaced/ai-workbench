#!/usr/bin/env python3
"""Run the environment suites used by CI."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

sys.dont_write_bytecode = True

_DISCOVER_SCRIPT = (
    "import json, sys, unittest\n"
    "sys.dont_write_bytecode = True\n"
    "def walk(suite):\n"
    "    ids = []\n"
    "    for item in suite:\n"
    "        if isinstance(item, unittest.TestSuite):\n"
    "            ids.extend(walk(item))\n"
    "        else:\n"
    "            ids.append(item.id())\n"
    "    return ids\n"
    "out = {}\n"
    "for name in sys.argv[1:]:\n"
    "    out[name] = walk(unittest.defaultTestLoader.loadTestsFromName(name))\n"
    "print(json.dumps(out))\n"
)

# Individual tests known to dominate wall-clock time; giving them solo shards
# started at t=0 eliminates tail stragglers without skipping any test.
_SOLO_SHARD_TESTS = {
    'test_native_worktree.Native.test_fixed_entry_startup_after_upgrade_and_rollback',
    'test_project_context_boundaries.Boundaries.test_all_profile_transitions_and_restore',
}


def _parse_jobs(default_cap=12):
    raw = os.environ.get('AIWB_TEST_JOBS')
    if raw is None or raw == '':
        return max(1, min(os.cpu_count() or 1, default_cap))
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit(f'Invalid AIWB_TEST_JOBS={raw!r}: expected a positive integer')
    if value < 1:
        raise SystemExit(f'Invalid AIWB_TEST_JOBS={raw!r}: must be >= 1')
    return value


def _isolated_env(home, extra=None):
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
    if extra:
        env.update(extra)
    return env


def _run_isolated(cwd, args, extra_env=None, capture=True):
    with tempfile.TemporaryDirectory(prefix='aiwb-environment-checks-') as directory:
        home = Path(directory).resolve()
        env = _isolated_env(home, extra_env)
        kwargs = {'cwd': cwd, 'env': env}
        if capture:
            kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return subprocess.run([sys.executable, '-B', *args], **kwargs)


def _discover_modules(tests_dir, modules):
    result = _run_isolated(tests_dir, ['-c', _DISCOVER_SCRIPT, *modules], capture=True)
    if result.returncode != 0:
        raise RuntimeError(f'unittest discovery failed (rc={result.returncode}):\n{result.stdout}')
    discovered = json.loads(result.stdout)
    for mod in modules:
        if not discovered.get(mod):
            raise RuntimeError(f'unittest discovery returned 0 tests for {mod}')
    return discovered


def _build_shards(discovered, shard_size=5):
    solo_shards = []
    regular_shards = []
    expected_total = sum(len(ids) for ids in discovered.values())

    # Submit heaviest modules first (LPT) so slow shards start early and do not
    # become tail stragglers; reporting still preserves deterministic order.
    submit_order = [
        'test_native_worktree',
        'test_cli_context',
        'test_botmux_context',
        'test_project_context_boundaries',
    ]
    for mod in submit_order:
        if mod not in discovered:
            continue
        remaining = []
        for test_id in discovered[mod]:
            if test_id in _SOLO_SHARD_TESTS:
                solo_shards.append((mod, [test_id]))
            else:
                remaining.append(test_id)
        if remaining:
            count = max(1, (len(remaining) + shard_size - 1) // shard_size)
            for idx in range(count):
                chunk = remaining[idx::count]
                if chunk:
                    regular_shards.append((mod, chunk))
    for mod, test_ids in discovered.items():
        if mod in submit_order:
            continue
        regular_shards.append((mod, list(test_ids)))

    all_shards = solo_shards + regular_shards
    flattened = [tid for _, chunk in all_shards for tid in chunk]
    if len(flattened) != expected_total or len(set(flattened)) != expected_total:
        raise RuntimeError('Internal sharding mismatch: discovered test inventory not preserved')
    return all_shards


def _run_sequential(tests):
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

    for cwd, args in suites:
        print('Running ' + ' '.join(args), flush=True)
        result = _run_isolated(cwd, args, extra_env={'AIWB_TEST_JOBS': '1'}, capture=False)
        if result.returncode:
            return result.returncode
    return 0


def _run_parallel(tests, jobs):
    if sys.version_info < (3, 11):
        with ThreadPoolExecutor(max_workers=2) as pool:
            reg_fut = pool.submit(
                _run_isolated, tests, ['regression.py'], {'AIWB_TEST_JOBS': str(jobs)}, True
            )
            toml_fut = pool.submit(
                _run_isolated,
                tests.parent,
                [
                    '-c',
                    'import project_context; assert project_context.load_toml_parser() is None; '
                    'print("No TOML parser check passed")',
                ],
                {'AIWB_TEST_JOBS': '1'},
                True,
            )
            reg_res = reg_fut.result()
            toml_res = toml_fut.result()
        print('Running regression.py', flush=True)
        print(reg_res.stdout, end='', flush=True)
        print('Running no-TOML parser check', flush=True)
        print(toml_res.stdout, end='', flush=True)
        return reg_res.returncode or toml_res.returncode

    modules = [
        'test_project_context_boundaries',
        'test_botmux_context',
        'test_cli_context',
        'test_native_worktree',
    ]
    discovered = _discover_modules(tests, modules)
    shards = _build_shards(discovered, shard_size=5)

    # Bound total concurrent workers across regression.py and py3.11 shards to
    # `jobs`. Acquire regression.py's slots up front (before submitting 1-slot
    # tasks) so multi-slot acquisition can never deadlock, then release them as
    # soon as regression.py completes so remaining shards use all `jobs` cores.
    reg_jobs = max(1, jobs // 2)
    sem = threading.BoundedSemaphore(jobs)
    for _ in range(reg_jobs):
        sem.acquire()

    def run_regression():
        try:
            return _run_isolated(tests, ['regression.py'], {'AIWB_TEST_JOBS': str(reg_jobs)}, True)
        finally:
            for _ in range(reg_jobs):
                sem.release()

    def run_one_slot(cwd, args):
        sem.acquire()
        try:
            return _run_isolated(cwd, args, {'AIWB_TEST_JOBS': '1'}, True)
        finally:
            sem.release()

    # Pool needs enough threads for regression.py plus up to `jobs` 1-slot tasks
    # (semaphore caps active subprocesses strictly to <= jobs at all times).
    with ThreadPoolExecutor(max_workers=jobs + 1) as pool:
        reg_fut = pool.submit(run_regression)
        shard_futs = []
        render_fut = None
        for idx, (mod, chunk) in enumerate(shards, 1):
            # Submit solo heavy shards first, then render suite, then regular shards.
            if idx == len(_SOLO_SHARD_TESTS) + 1 and render_fut is None:
                render_fut = pool.submit(run_one_slot, tests, ['test_project_context_render.py'])
            shard_futs.append((
                mod,
                chunk,
                pool.submit(run_one_slot, tests, ['-m', 'unittest', *chunk]),
            ))
        if render_fut is None:
            render_fut = pool.submit(run_one_slot, tests, ['test_project_context_render.py'])

        reg_res = reg_fut.result()
        render_res = render_fut.result()
        shard_results = [(mod, chunk, fut.result()) for mod, chunk, fut in shard_futs]

    failures = []
    print('Running regression.py', flush=True)
    print(reg_res.stdout, end='', flush=True)
    if reg_res.returncode:
        failures.append(('regression.py', reg_res.returncode))

    print('Running test_project_context_render.py', flush=True)
    print(render_res.stdout, end='', flush=True)
    if render_res.returncode:
        failures.append(('test_project_context_render.py', render_res.returncode))

    by_module = {mod: [] for mod in modules}
    for mod, chunk, res in shard_results:
        by_module[mod].append((chunk, res))

    for mod in modules:
        mod_shards = by_module[mod]
        total_tests = sum(len(chunk) for chunk, _ in mod_shards)
        mod_failures = [(chunk, res) for chunk, res in mod_shards if res.returncode != 0]
        print(f'Running {mod} ({total_tests} tests across {len(mod_shards)} shards)', flush=True)
        if mod_failures:
            for chunk, res in mod_failures:
                print(f'--- FAILED shard ({", ".join(chunk)}) rc={res.returncode} ---', flush=True)
                print(res.stdout, end='', flush=True)
            failures.append((mod, mod_failures[0][1].returncode))
        else:
            print(f'Ran {total_tests} tests in {mod}\nOK', flush=True)

    if failures:
        print('\nEnvironment checks FAILED:', flush=True)
        for label, rc in failures:
            print(f'  - {label} (rc={rc})', flush=True)
        return failures[0][1]
    return 0


def main():
    jobs = _parse_jobs()
    tests = Path(__file__).resolve().parent
    if jobs <= 1:
        return _run_sequential(tests)
    return _run_parallel(tests, jobs)


if __name__ == '__main__':
    sys.exit(main())
