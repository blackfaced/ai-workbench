#!/usr/bin/env python3
"""Isolated ACP fixture tests; no real HOME, configuration or model calls."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shlex
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True

ENV_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENV_DIR))
import kimi_skills_discovery as discovery
ARTIFACTS = Path(tempfile.mkdtemp(prefix="aiwb-kimi-fixtures-"))


def _probe_workers(limit):
    raw = os.environ.get("AIWB_TEST_JOBS")
    if raw:
        try:
            return max(1, min(int(raw), limit))
        except ValueError:
            pass
    return max(1, min(os.cpu_count() or 1, limit))

SERVER = r'''#!/usr/bin/env python3
import json, os, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
root = os.path.dirname(os.path.abspath(__file__))
assert sys.argv[1:] == ["acp"]
def write_atomic(name, text):
    dst = os.path.join(root, name)
    tmp = dst + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, dst)
with open(os.path.join(root, "mode")) as f:
    mode = f.read()
write_atomic("pid", str(os.getpid()))
if mode == "config":
    sys.exit(2)
if mode == "child":
    import subprocess
    child = subprocess.Popen([sys.executable, "-S", "-B", "-c", "import time; time.sleep(30)"])
    write_atomic("child-pid", str(child.pid))
def emit(value):
    print(json.dumps(value), flush=True)
for raw in sys.stdin:
    req = json.loads(raw)
    with open(os.path.join(root, "requests"), "a") as f:
        f.write(req["method"] + "\n")
    assert req["method"] in ("initialize", "session/new")
    if req["method"] == "initialize":
        if mode == "init-error":
            emit({"jsonrpc":"2.0", "id":1, "error":{"code":-32000,"message":"secret-error"}})
        else:
            emit({"jsonrpc":"2.0", "id":1, "result":{"protocolVersion":1}})
        continue
    assert req["params"]["mcpServers"] == []
    assert os.path.isabs(req["params"]["cwd"])
    if mode in ("silent", "child"):
        time.sleep(30)
        continue
    if mode == "partial":
        sys.stdout.write('{"jsonrpc":'); sys.stdout.flush(); time.sleep(30)
        continue
    if mode == "malformed":
        print("not json", flush=True); continue
    if mode == "new-error":
        emit({"jsonrpc":"2.0", "id":2, "error":{"code":-32602,"message":"secret-error"}}); continue
    result = {"jsonrpc":"2.0", "id":2, "result":{"sessionId":"fixture-session"}}
    commands = [{"name":"skill:demo-skill", "description":"fixture"},
                {"name":"skill:README", "description":"upstream index"}]
    if mode == "empty": commands = []
    if mode == "duplicate": commands += commands[:1]
    if mode == "bad-shape": commands = {}
    if mode == "bad-entry": commands = [{"name":"skill:demo-skill"}]
    update = {"jsonrpc":"2.0", "method":"session/update", "params":{
        "sessionId":"other" if mode == "wrong-session" else "fixture-session",
        "update":{"sessionUpdate":"available_commands_update", "availableCommands":commands}}}
    if mode == "before":
        # Notification and response in a single pipe write must both survive buffering.
        sys.stdout.write(json.dumps(update)+"\n"+json.dumps(result)+"\n");sys.stdout.flush()
    else:
        emit(result)
        if mode not in ("no-list", "early-eof"): emit(update)
    if mode == "early-eof": sys.exit(0)
'''

class KimiDiscoveryTest(unittest.TestCase):
    def test_explicit_command_runs_nonexecutable_script_with_spaces(self):
        client = self.fixture("after")
        p = subprocess.run([sys.executable, str(ENV_DIR / "kimi_skills_discovery.py"),
                            "--", sys.executable, str(client)], env=self.env,
                           capture_output=True, text=True, timeout=8)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("demo-skill\tacp:skill:demo-skill", p.stdout)

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=ARTIFACTS))
        self.env = dict(
            os.environ,
            HOME=str(self.root),
            XDG_CONFIG_HOME=str(self.root / ".config"),
            XDG_DATA_HOME=str(self.root / ".local/share"),
            XDG_STATE_HOME=str(self.root / ".local/state"),
            GIT_CONFIG_GLOBAL=str(self.root / ".gitconfig"),
            PYTHONDONTWRITEBYTECODE="1",
            AIWB_DISCOVERY_TIMEOUT="5",
        )

    def fixture(self, mode):
        # Every attempt owns fresh PID/request evidence; prior subtests cannot mask startup failure.
        attempt = Path(tempfile.mkdtemp(prefix=mode + "-", dir=self.root))
        client = attempt / "fixture with spaces.py"
        client.write_text(SERVER)
        (attempt / "mode").write_text(mode)
        return client

    def _run_probe(self, mode):
        client = self.fixture(mode)
        attempt = client.parent
        timeout_case = mode in ("no-list", "wrong-session", "partial", "silent", "child")
        # Timeout cases must leave enough headroom for fixture startup and the
        # initialize + session/new handshake under parallel -B test runs while
        # still enforcing a short deadline well below the 30s fixture sleep.
        env = dict(self.env, AIWB_DISCOVERY_TIMEOUT="2.0" if timeout_case else "5")
        started = time.monotonic()
        p = subprocess.run([sys.executable, "-B", str(ENV_DIR / "kimi_skills_discovery.py"),
                            "--", sys.executable, "-S", "-B", str(client)], env=env, capture_output=True, text=True, timeout=8)
        elapsed = time.monotonic() - started
        (attempt / "result.json").write_text(json.dumps({"returncode": p.returncode, "stdout": p.stdout, "stderr": p.stderr}))
        pid_file = attempt / "pid"
        pid_exists = pid_file.exists()
        pid_alive = False
        if pid_exists:
            try:
                os.kill(int(pid_file.read_text()), 0)
                pid_alive = True
            except ProcessLookupError:
                pid_alive = False
        requests_file = attempt / "requests"
        reqs = requests_file.read_text().splitlines() if requests_file.exists() else []
        child_pid_exists = False
        child_state = None
        if mode == "child":
            child_pid_file = attempt / "child-pid"
            child_pid_exists = child_pid_file.exists()
            if child_pid_exists:
                child_pid = int(child_pid_file.read_text())
                child_state = subprocess.run(["ps", "-o", "stat=", "-p", str(child_pid)], capture_output=True, text=True)
        return {
            "proc": p,
            "elapsed": elapsed,
            "timeout_case": timeout_case,
            "pid_exists": pid_exists,
            "pid_alive": pid_alive,
            "reqs": reqs,
            "child_pid_exists": child_pid_exists,
            "child_state": child_state,
        }

    def _assert_probe(self, mode, obs):
        p = obs["proc"]
        self.assertLess(obs["elapsed"], 5 if obs["timeout_case"] else 8)
        # Exit status is not enough: ensure the actual client PID was reaped.
        self.assertTrue(obs["pid_exists"], p.stderr)
        self.assertFalse(obs["pid_alive"], "fixture client PID still alive: " + p.stderr)
        expected = [] if mode == "config" else ["initialize"] if mode == "init-error" else ["initialize", "session/new"]
        self.assertEqual(obs["reqs"], expected, p.stderr)
        if mode == "child":
            self.assertTrue(obs["child_pid_exists"], p.stderr)
            state = obs["child_state"]
            self.assertTrue(state.returncode == 1 or state.stdout.strip().startswith("Z"), state.stdout)
        return p

    def probe(self, mode):
        return self._assert_probe(mode, self._run_probe(mode))

    def test_notifications_before_and_after_response(self):
        modes = ("before", "after")
        workers = _probe_workers(len(modes))
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                observations = list(pool.map(self._run_probe, modes))
        else:
            observations = [self._run_probe(mode) for mode in modes]
        for mode, obs in zip(modes, observations):
            with self.subTest(mode=mode):
                p = self._assert_probe(mode, obs)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn("demo-skill\tacp:skill:demo-skill", p.stdout)
                self.assertIn("README\tacp:skill:README", p.stdout)

    def test_failures_are_not_partial_success_or_secret_output(self):
        modes = ("config", "init-error", "new-error", "malformed", "bad-shape", "bad-entry",
                 "early-eof", "duplicate", "no-list", "wrong-session", "partial", "silent")
        workers = _probe_workers(4)
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                observations = list(pool.map(self._run_probe, modes))
        else:
            observations = [self._run_probe(mode) for mode in modes]
        for mode, obs in zip(modes, observations):
            with self.subTest(mode=mode):
                p = self._assert_probe(mode, obs)
                timeout_case = mode in ("no-list", "wrong-session", "partial", "silent")
                self.assertEqual(p.returncode, 4 if timeout_case else 5, p.stderr)
                if timeout_case: self.assertIn("timed out", p.stderr)
                self.assertEqual(p.stdout, "")
                self.assertNotIn("secret-error", p.stderr)
                self.assertTrue(p.stderr.strip())

    def test_empty_list_is_valid_discovery_but_not_profile_acceptance(self):
        p = self.probe("empty")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, "")

    def test_timeout_reaps_descendant(self):
        p = self.probe("child")
        self.assertEqual(p.returncode, 4, p.stderr)
        self.assertIn("timed out", p.stderr)

    def test_cleanup_permission_error_only_ignored_for_departed_group(self):
        for stage in (0, 1):
            with self.subTest(stage=stage):
                proc = mock.Mock(pid=12345)
                error = PermissionError("group departed during signal")
                effects = [error, None] if stage == 0 else [None, error]
                with mock.patch.object(discovery, "discover", side_effect=TimeoutError), \
                     mock.patch.object(discovery.subprocess, "Popen", return_value=proc), \
                     mock.patch.object(discovery.os, "killpg", side_effect=effects), \
                     mock.patch.object(discovery.subprocess, "run", return_value=subprocess.CompletedProcess(
                         [], 0, stdout="12345 Z\n", stderr="")), \
                     mock.patch.object(discovery, "reap") as reaper:
                    self.assertEqual(discovery.main(["fixture"]), 4)
                    reaper.assert_called_once_with(proc)

    def test_cleanup_live_permission_denial_is_not_hidden(self):
        for stage in (0, 1):
            with self.subTest(stage=stage):
                proc = mock.Mock(pid=12345)
                error = PermissionError("still-live group")
                effects = [error, None] if stage == 0 else [None, error]
                with mock.patch.object(discovery, "discover", side_effect=TimeoutError), \
                     mock.patch.object(discovery.subprocess, "Popen", return_value=proc), \
                     mock.patch.object(discovery.os, "killpg", side_effect=effects), \
                     mock.patch.object(discovery.subprocess, "run", return_value=subprocess.CompletedProcess(
                         [], 0, stdout="12345 S\n", stderr="")), \
                     mock.patch.object(discovery, "reap") as reaper:
                    self.assertEqual(discovery.main(["fixture"]), 5)
                    reaper.assert_called_once_with(proc)

    def test_group_permission_fallback_fails_closed(self):
        proc = mock.Mock(pid=12345)
        for output, code, allowed in (("", 0, True), ("12345 Z\n", 0, True),
                                      ("12345 Z\n12345 S\n", 0, False),
                                      ("malformed\n", 0, False), ("", 1, False)):
            with self.subTest(output=output, code=code), \
                 mock.patch.object(discovery.os, "killpg", side_effect=PermissionError), \
                 mock.patch.object(discovery.subprocess, "run", return_value=subprocess.CompletedProcess(
                     [], code, stdout=output, stderr="")):
                if allowed:
                    discovery.signal_owned_group(proc, 15)
                else:
                    with self.assertRaises(PermissionError):
                        discovery.signal_owned_group(proc, 15)

        with mock.patch.object(discovery.os, "killpg", side_effect=PermissionError), \
             mock.patch.object(discovery.subprocess, "run", side_effect=subprocess.TimeoutExpired("ps", 2)):
            with self.assertRaises(PermissionError):
                discovery.signal_owned_group(proc, 15)

    def test_command_usage_and_legacy_binary_errors(self):
        for args, code in [(["--"], 2), (["one", "two"], 2), (["/bin/false"], 5)]:
            with self.subTest(args=args):
                p = subprocess.run([sys.executable, str(ENV_DIR / "kimi_skills_discovery.py")] + args,
                                   env=self.env, capture_output=True, text=True, timeout=8)
                self.assertEqual(p.returncode, code, p.stderr)
                self.assertEqual(p.stdout, "")

    def test_only_requires_selected_skills_but_keeps_full_discovery(self):
        from regression import Sandbox, DEMO_SKILL, base_profile
        box = Sandbox(str(self.root / "scoped-repo"))
        client = self.fixture("after")
        spec = {"discovery_cmd": shlex.join([sys.executable, "kimi_skills_discovery.py",
                                             "--", sys.executable, str(client)]),
                "discovery_format": "commands", "require_profile_skills": True}
        extra = dict(DEMO_SKILL, id="extra-skill", name="extra-skill",
                     clients={"shared": {"dir": "~/.agents/skills",
                                         "frontmatter": "skills/demo-skill/clients/extra.md"}})
        Path(box.repo, "skills/demo-skill/clients/extra.md").write_text(
            "---\nname: extra-skill\ndescription: isolated companion fixture\n---\n")
        profile = base_profile([DEMO_SKILL, extra],
                               {"kimi": spec, "shared": {"skills_dir": "~/.agents/skills"}})
        box.profile(profile)
        self.assertEqual(box.run("apply", "--profile", "harness", "--only", "demo-skill")[0], 0)
        code, output = box.run("check", "--profile", "harness", "--only", "demo-skill")
        self.assertEqual(code, 0, output)
        self.assertIn("额外原生命令 skill:README", output)
        code, output = box.run("check", "--profile", "harness")
        self.assertEqual(code, 1, output)
        self.assertIn("缺少 Profile Skill ✗ extra-skill", output)
        profile["components"][0] = dict(DEMO_SKILL, install_with=["extra-skill"])
        box.profile(profile)
        self.assertEqual(box.run("apply", "--profile", "harness", "--only", "demo-skill")[0], 0)
        code, output = box.run("check", "--profile", "harness", "--only", "demo-skill")
        self.assertEqual(code, 1, output)
        self.assertIn("缺少 Profile Skill ✗ extra-skill", output)

    def test_profile_check_requires_selected_skills_and_preserves_readme(self):
        from regression import Sandbox, DEMO_SKILL, base_profile
        box = Sandbox(str(self.root / "repo-test"))
        spec = {"discovery_cmd": "",
                "discovery_format":"commands", "require_profile_skills":True}
        box.profile(base_profile([DEMO_SKILL], {"kimi":spec,"shared":{"skills_dir":"~/.agents/skills"}}))
        self.assertEqual(box.run("apply", "--profile", "harness")[0], 0)
        readme = Path(box.path(".agents", "skills", "README.md"))
        readme.write_text("upstream index must survive\n")
        for mode, expected in [("after",0),("empty",1),("new-error",1)]:
            client = self.fixture(mode)
            spec["discovery_cmd"] = shlex.join([sys.executable, "kimi_skills_discovery.py", "--", sys.executable, str(client)])
            box.profile(base_profile([DEMO_SKILL], {"kimi":spec,"shared":{"skills_dir":"~/.agents/skills"}}))
            code, out = box.run("check", "--profile", "harness")
            (self.root / (mode+".env-check.txt")).write_text(out)
            self.assertEqual(code, expected, out)
            if mode == "empty": self.assertIn("缺少 Profile Skill", out)
            if mode == "new-error": self.assertIn("原生发现失败", out)
            if mode == "after": self.assertIn("额外原生命令 skill:README", out)
            self.assertEqual(readme.read_text(), "upstream index must survive\n")

if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(KimiDiscoveryTest))
    if result.wasSuccessful():
        shutil.rmtree(ARTIFACTS)
    else:
        print("First failure evidence retained:", ARTIFACTS)
    sys.exit(0 if result.wasSuccessful() else 1)
