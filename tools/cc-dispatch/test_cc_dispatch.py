#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cc_dispatch 的离线测试。

覆盖四类风险：

  1. 续跑跑错仓 —— 必须拒绝；
  2. 配置缺失或指向本机代理 —— 必须拒绝并说明原因；
  3. 凭据外泄 —— 错误信息不得包含 token；
  4. 参数缺失 —— 给出可读错误而不是静默执行。

只用标准库，兼容 Python 3.9；不联网、不启动真实 claude 进程。

    python3 tools/cc-dispatch/test_cc_dispatch.py
"""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import cc_dispatch as cd

PLACEHOLDER_BASE = "https://gateway.example/api"


class TempHome:
    """在临时目录里造出 ~/.claude 的最小结构。"""

    def __init__(self, tmpdir):
        self.tmpdir = tmpdir
        self.projects = os.path.join(tmpdir, "projects")
        os.makedirs(self.projects, exist_ok=True)

    def write_config(self, base_url=PLACEHOLDER_BASE, token="tok-placeholder",
                     model="model-placeholder", name="cfg.json"):
        path = os.path.join(self.tmpdir, name)
        with open(path, "w") as f:
            json.dump({"providers": {"default": {
                "base_url": base_url,
                "auth_token": token,
                "model": model,
            }}}, f)
        return path

    def write_transcript(self, session_id, cwd):
        slug = cwd.replace("/", "-")
        d = os.path.join(self.projects, slug)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, session_id + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"type": "attachment", "cwd": cwd}) + "\n")
            f.write(json.dumps({"type": "user",
                                "message": {"role": "user", "content": "hi"}}) + "\n")
        return path


class ConfigTestCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.home = TempHome(self._td.name)

    def tearDown(self):
        self._td.cleanup()


class TestConfigLoading(ConfigTestCase):
    def test_reads_provider_triple(self):
        path = self.home.write_config()
        p = cd.resolve_provider(cd.load_config(path))
        self.assertEqual(p["base_url"], PLACEHOLDER_BASE)
        self.assertEqual(p["auth_token"], "tok-placeholder")
        self.assertEqual(p["model"], "model-placeholder")

    def test_missing_file_is_reported(self):
        with self.assertRaises(cd.DispatchError) as ctx:
            cd.load_config(os.path.join(self._td.name, "nope.json"))
        self.assertIn("不存在", str(ctx.exception))

    def test_invalid_json_is_reported(self):
        path = os.path.join(self._td.name, "bad.json")
        with open(path, "w") as f:
            f.write("{not json")
        with self.assertRaises(cd.DispatchError) as ctx:
            cd.load_config(path)
        self.assertIn("JSON", str(ctx.exception))

    def test_unknown_provider_lists_available(self):
        path = self.home.write_config()
        with self.assertRaises(cd.DispatchError) as ctx:
            cd.resolve_provider(cd.load_config(path), "missing")
        self.assertIn("default", str(ctx.exception))

    def test_loopback_base_url_is_rejected(self):
        """本机代理端口会随宿主进程失效，不能用于后台会话。"""
        for bad in ("http://127.0.0.1:8811", "http://localhost:5000",
                    "http://[::1]:9000"):
            path = self.home.write_config(base_url=bad)
            with self.assertRaises(cd.DispatchError) as ctx:
                cd.resolve_provider(cd.load_config(path))
            self.assertIn("本机端口", str(ctx.exception))

    def test_loopback_variants_rejected(self):
        """漏网写法也必须拦：0.0.0.0、host.docker.internal、无 scheme、127.x。"""
        for bad in ("http://0.0.0.0:8811", "http://host.docker.internal:8811",
                    "127.0.0.1:8811", "http://127.0.0.2:9000",
                    "HTTPS://LOCALHOST/api", "http://[::1]:9000"):
            path = self.home.write_config(base_url=bad)
            with self.assertRaises(cd.DispatchError, msg=bad):
                cd.resolve_provider(cd.load_config(path))

    def test_remote_host_still_allowed(self):
        path = self.home.write_config(base_url="https://gateway.example/api")
        p = cd.resolve_provider(cd.load_config(path))
        self.assertEqual(p["base_url"], "https://gateway.example/api")
        self.assertFalse(p["allow_loopback"])

    def test_permanent_local_bridge_allowed_with_explicit_opt_in(self):
        path = os.path.join(self._td.name, "bridge.json")
        with open(path, "w") as f:
            json.dump({"providers": {"default": {
                "base_url": "http://127.0.0.1:18080",
                "allow_loopback": True,
                "auth_token": "local-bridge-token",
                "model": "example-model",
                "env": {"CLAUDE_STREAM_IDLE_TIMEOUT_MS": "930000"},
                "override_settings": True,
                "settings": {"modelSettings": {"example-model": {"effortLevel": "high"}}},
            }}}, f)
        p = cd.resolve_provider(cd.load_config(path))
        self.assertTrue(p["allow_loopback"])
        self.assertEqual(p["env"]["CLAUDE_STREAM_IDLE_TIMEOUT_MS"], "930000")
        gen_dir = os.path.join(self._td.name, "generated")
        settings_path = cd.materialize_provider_settings(p, state_dir=gen_dir)
        self.assertTrue(os.path.isfile(settings_path))
        self.assertEqual(os.stat(settings_path).st_mode & 0o777, 0o600)
        with open(settings_path) as f:
            data = json.load(f)
        self.assertEqual(data["model"], "example-model")
        self.assertEqual(data["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:18080")
        self.assertEqual(data["env"]["ANTHROPIC_AUTH_TOKEN"], "local-bridge-token")
        self.assertEqual(data["env"]["ANTHROPIC_MODEL"], "example-model")
        self.assertEqual(data["env"]["CLAUDE_STREAM_IDLE_TIMEOUT_MS"], "930000")
        self.assertEqual(data["modelSettings"]["example-model"]["effortLevel"], "high")
        argv = cd.build_start_argv(self._td.name, "w1", "go", binary="/bin/claude",
                                   settings_path=settings_path)
        self.assertEqual(argv[:4], ["/bin/claude", "--bg", "--settings", settings_path])
        self.assertNotIn("local-bridge-token", " ".join(argv))

    def test_env_sourced_token_not_written_to_generated_settings(self):
        path = os.path.join(self._td.name, "envbridge.json")
        with open(path, "w") as f:
            json.dump({"providers": {"default": {
                "base_url": "https://gateway.example/api",
                "auth_token_env": "CC_TEST_SECRET_ENV",
                "model": "example-model",
                "override_settings": True,
            }}}, f)
        with mock.patch.dict(os.environ, {"CC_TEST_SECRET_ENV": "ephemeral-secret"}):
            p = cd.resolve_provider(cd.load_config(path))
        settings_path = cd.materialize_provider_settings(p, state_dir=os.path.join(self._td.name, "gen"))
        with open(settings_path) as f:
            data = json.load(f)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", data["env"])
        self.assertNotIn("ephemeral-secret", json.dumps(data))

    def test_provider_settings_conflicts_and_invalid_types_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.resolve_provider({"providers": {"default": {
                "base_url": "http://127.0.0.1:18080", "allow_loopback": "yes", "auth_token": "t",
            }}})
        with self.assertRaises(cd.DispatchError):
            cd.resolve_provider({"providers": {"default": {
                "base_url": PLACEHOLDER_BASE, "auth_token": "t",
                "settings_file": "/tmp/a.json", "settings": {"model": "m"},
            }}})
        with self.assertRaises(cd.DispatchError):
            cd.resolve_provider({"providers": {"default": {
                "base_url": PLACEHOLDER_BASE, "auth_token": "t",
                "env": {"BAD": "line1\nline2"},
            }}})

    def test_model_priority_selects_first_healthy_and_isolates_settings_files(self):
        cfg = {"providers": {"default": {
            "base_url": PLACEHOLDER_BASE,
            "auth_token": "tok-placeholder",
            "model": "model-a",
            "model_priority": ["model-a", "model-b", "model-c"],
            "model_probe_timeout_seconds": 5,
            "override_settings": True,
        }}}
        p = cd.resolve_provider(cfg)
        seen = []

        def fake_probe(base, token, model, timeout):
            seen.append((model, timeout))
            if model == "model-a":
                return False, "timeout>5s"
            if model == "model-b":
                return True, "1.2s"
            return True, "0.5s"

        chosen, results = cd.select_provider_model(p, probe_fn=fake_probe)
        self.assertEqual(chosen["model"], "model-b")
        self.assertEqual(seen, [("model-a", 5.0), ("model-b", 5.0)])
        self.assertEqual(len(results), 2)
        summary = cd._format_probe_summary(chosen["model"], results)
        self.assertIn("model-b", summary)
        self.assertIn("model-a=timeout>5s", summary)

        gen_dir = os.path.join(self._td.name, "gen-multi")
        path_a = cd.materialize_provider_settings(dict(p, model="model-a"), state_dir=gen_dir)
        path_b = cd.materialize_provider_settings(chosen, state_dir=gen_dir)
        self.assertNotEqual(path_a, path_b)
        with open(path_a) as f:
            self.assertEqual(json.load(f)["model"], "model-a")
        with open(path_b) as f:
            self.assertEqual(json.load(f)["model"], "model-b")

    def test_model_priority_cli_model_skips_probe_and_all_fail_falls_back(self):
        cfg = {"providers": {"default": {
            "base_url": PLACEHOLDER_BASE,
            "auth_token": "tok-placeholder",
            "model_priority": ["model-a", "model-b"],
        }}}
        p = cd.resolve_provider(cfg)
        self.assertEqual(p["model"], "model-a")

        def boom(*_args):
            raise AssertionError("should not probe when --model is explicit")

        chosen, results = cd.select_provider_model(p, cli_model="model-c", probe_fn=boom)
        self.assertEqual(chosen["model"], "model-c")
        self.assertEqual(results, [])

        fallback, fail_results = cd.select_provider_model(
            p, probe_fn=lambda *_args: (False, "HTTP 503")
        )
        self.assertEqual(fallback["model"], "model-a")
        self.assertEqual(len(fail_results), 2)
        self.assertIn("回退使用 model-a", cd._format_probe_summary(fallback["model"], fail_results))

    def test_probe_model_against_local_http_fixture_redacts_secret(self):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                model = body.get("model")
                if model == "good-model":
                    payload = json.dumps({"id": "m1", "type": "message", "content": []}).encode()
                    self.send_response(200)
                else:
                    payload = b'{"type":"error"}'
                    self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{port}"
            ok, detail = cd.probe_model(url, "secret-token-xyz", "good-model", timeout=3.0)
            self.assertTrue(ok, detail)
            bad_ok, bad_detail = cd.probe_model(url, "secret-token-xyz", "busy-model", timeout=3.0)
            self.assertFalse(bad_ok)
            self.assertEqual(bad_detail, "HTTP 503")
            self.assertNotIn("secret-token-xyz", bad_detail)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_invalid_model_priority_and_timeout_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.resolve_provider({"providers": {"default": {
                "base_url": PLACEHOLDER_BASE, "auth_token": "t",
                "model_priority": "not-a-list",
            }}})
        with self.assertRaises(cd.DispatchError):
            cd.resolve_provider({"providers": {"default": {
                "base_url": PLACEHOLDER_BASE, "auth_token": "t",
                "model_probe_timeout_seconds": 0.1,
            }}})
        with self.assertRaises(cd.DispatchError):
            cd.resolve_provider({"providers": {"default": {
                "base_url": PLACEHOLDER_BASE, "auth_token": "t",
                "model_probe_timeout_seconds": True,
            }}})

    def test_missing_token_is_reported(self):
        path = self.home.write_config(token="")
        with self.assertRaises(cd.DispatchError) as ctx:
            cd.resolve_provider(cd.load_config(path))
        self.assertIn("auth_token", str(ctx.exception))

    def test_token_from_env(self):
        path = os.path.join(self._td.name, "envcfg.json")
        with open(path, "w") as f:
            json.dump({"providers": {"default": {
                "base_url": PLACEHOLDER_BASE,
                "auth_token_env": "CC_TEST_TOKEN",
            }}}, f)
        with mock.patch.dict(os.environ, {"CC_TEST_TOKEN": "from-env"}):
            p = cd.resolve_provider(cd.load_config(path))
        self.assertEqual(p["auth_token"], "from-env")

    def test_empty_env_token_is_reported(self):
        path = os.path.join(self._td.name, "envcfg2.json")
        with open(path, "w") as f:
            json.dump({"providers": {"default": {
                "base_url": PLACEHOLDER_BASE,
                "auth_token_env": "CC_TEST_ABSENT_TOKEN",
            }}}, f)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CC_TEST_ABSENT_TOKEN", None)
            with self.assertRaises(cd.DispatchError) as ctx:
                cd.resolve_provider(cd.load_config(path))
        self.assertIn("CC_TEST_ABSENT_TOKEN", str(ctx.exception))


class TestResumeGuard(ConfigTestCase):
    """续跑前必须核验 session 归属目录。"""

    def setUp(self):
        super().setUp()
        self.home.write_transcript("abc-123", "/work/repo-a")

    def test_same_dir_allowed(self):
        cd.assert_resume_dir("abc-123", "/work/repo-a",
                             projects_root=self.home.projects)

    def test_trailing_slash_normalised(self):
        cd.assert_resume_dir("abc-123", "/work/repo-a/",
                             projects_root=self.home.projects)

    def test_different_dir_rejected(self):
        with self.assertRaises(cd.DispatchError) as ctx:
            cd.assert_resume_dir("abc-123", "/work/repo-b",
                                 projects_root=self.home.projects)
        msg = str(ctx.exception)
        self.assertIn("repo-a", msg)
        self.assertIn("repo-b", msg)

    def test_unknown_session_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.assert_resume_dir("ghost", "/work/repo-a",
                                 projects_root=self.home.projects)

    def test_resume_missing_directory_reported_clearly(self):
        """目录不存在时应说目录，而不是把 cwd 错误报成找不到二进制。"""
        args = mock.Mock(session_id="abc-123", directory="/definitely/not/here",
                         prompt="go", provider="default")
        with mock.patch.object(cd, "projects_root",
                               return_value=self.home.projects):
            with self.assertRaises(cd.DispatchError) as ctx:
                cd.cmd_resume(args)
        msg = str(ctx.exception)
        self.assertIn("目录不存在", msg)
        self.assertNotIn("无法执行", msg)

    def test_running_session_rejected_before_resume(self):
        args = mock.Mock(session_id="abc-123", directory="/work/repo-a",
                         prompt="go", provider="default")
        with mock.patch.object(cd, "projects_root",
                               return_value=self.home.projects), \
             mock.patch.object(cd.os.path, "isdir", return_value=True), \
             mock.patch.object(cd, "is_session_running", return_value=True):
            with self.assertRaises(cd.DispatchError) as ctx:
                cd.cmd_resume(args)
        self.assertIn("claude attach", str(ctx.exception))


class TestArgValidation(unittest.TestCase):
    def test_empty_dir_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.validate_start_args("", "n", "p")

    def test_missing_dir_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.validate_start_args("/definitely/not/here", "n", "p")

    def test_empty_name_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.validate_start_args("/tmp", "", "p")

    def test_name_with_separator_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.validate_start_args("/tmp", "a/b", "p")

    def test_empty_prompt_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.validate_start_args("/tmp", "n", "   ")

    def test_valid_args_pass(self):
        cd.validate_start_args("/tmp", "worker-1", "do something")


class TestEnvStripping(unittest.TestCase):
    """daemon 会把污染变量传染给 worker，必须剥掉。"""

    def test_anthropic_and_messaging_vars_stripped(self):
        env = {
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:55884",
            "ANTHROPIC_AUTH_TOKEN": "wrapper-token",
            "ANTHROPIC_MODEL": "some-model",
            "CLAUDE_CODE_MESSAGING_SOCKET": "/tmp/s.sock",
            "CLAUDE_CODE_MESSAGING_TOKEN": "t",
            "CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS": "abc",
            "PATH": "/usr/bin",
            "HOME": "/home/x",
        }
        out = cd.clean_env(env)
        for k in cd.STRIP_ENV:
            self.assertNotIn(k, out)
        self.assertEqual(out["PATH"], "/usr/bin")
        self.assertEqual(out["HOME"], "/home/x")


class TestCredentialSafety(ConfigTestCase):
    def test_redact_masks_token(self):
        line = "failed with token tok-placeholder in header"
        self.assertNotIn("tok-placeholder", cd.redact(line, ["tok-placeholder"]))

    def test_config_errors_do_not_leak_token(self):
        path = self.home.write_config(base_url="http://127.0.0.1:1",
                                      token="super-secret-value")
        with self.assertRaises(cd.DispatchError) as ctx:
            cd.resolve_provider(cd.load_config(path))
        self.assertNotIn("super-secret-value", str(ctx.exception))


class TestCommandBuilding(unittest.TestCase):
    def test_start_uses_binary_and_bg(self):
        argv = cd.build_start_argv("/work/a", "w1", "do it", binary="/bin/claude")
        self.assertEqual(argv[0], "/bin/claude")
        self.assertIn("--bg", argv)
        self.assertEqual(argv[-2:], ["w1", "do it"])

    def test_resume_uses_print_mode(self):
        argv = cd.build_resume_argv("sid-1", "go", binary="/bin/claude")
        self.assertEqual(argv[:4], ["/bin/claude", "--resume", "sid-1", "-p"])
        self.assertEqual(argv[-1], "go")

    def test_start_defaults_to_dont_ask(self):
        """后台会话无终端确认，默认 dontAsk 才不会卡在权限弹窗。"""
        argv = cd.build_start_argv("/work/a", "w1", "do it", binary="/bin/claude")
        self.assertIn("--permission-mode", argv)
        i = argv.index("--permission-mode")
        self.assertEqual(argv[i + 1], "dontAsk")

    def test_resume_defaults_to_dont_ask(self):
        argv = cd.build_resume_argv("sid-1", "go", binary="/bin/claude")
        i = argv.index("--permission-mode")
        self.assertEqual(argv[i + 1], "dontAsk")

    def test_permission_mode_override(self):
        argv = cd.build_start_argv("/work/a", "w1", "do it", binary="/bin/claude",
                                   permission_mode="bypassPermissions")
        i = argv.index("--permission-mode")
        self.assertEqual(argv[i + 1], "bypassPermissions")
        self.assertNotIn("--disallowedTools", argv)
        self.assertEqual(argv[-2:], ["w1", "do it"])

    def test_bypass_accepts_empty_disallowed_tools(self):
        argv = cd.build_start_argv("/work/a", "w1", "do it", binary="/bin/claude",
                                   permission_mode="bypassPermissions",
                                   disallowed_tools=[])
        self.assertNotIn("--disallowedTools", argv)

    def test_bypass_resume_terminates_disallowed_tools_before_prompt(self):
        argv = cd.build_resume_argv("sid-1", "go", binary="/bin/claude",
                                    permission_mode="bypassPermissions",
                                    disallowed_tools=["Bash(curl *)"])
        self.assertEqual(argv[:4], ["/bin/claude", "--resume", "sid-1", "-p"])
        self.assertIn("--disallowedTools", argv)
        self.assertIn("Bash(curl *)", argv)
        self.assertEqual(argv[-2:], ["--", "go"])

    def test_resume_background_uses_bg_flag(self):
        argv = cd.build_resume_argv("sid-1", "go", binary="/bin/claude",
                                    permission_mode="bypassPermissions",
                                    background=True)
        self.assertEqual(argv[:4], ["/bin/claude", "--bg", "--resume", "sid-1"])
        self.assertNotIn("-p", argv)
        self.assertNotIn("--disallowedTools", argv)
        self.assertEqual(argv[-1], "go")

    def test_start_guards_dash_prefixed_prompt(self):
        argv = cd.build_start_argv("/work/a", "w1", "-check this", binary="/bin/claude")
        self.assertEqual(argv[-3:], ["w1", "--", "-check this"])

    def test_allow_dangerously_skip_flag_passed_only_when_not_bypass(self):
        argv = cd.build_start_argv("/work/a", "w1", "do it", binary="/bin/claude",
                                   permission_mode="dontAsk",
                                   allow_dangerously_skip_permissions=True)
        self.assertIn("--allow-dangerously-skip-permissions", argv)
        bypass = cd.build_start_argv("/work/a", "w1", "do it", binary="/bin/claude",
                                     permission_mode="bypassPermissions",
                                     allow_dangerously_skip_permissions=True)
        self.assertNotIn("--allow-dangerously-skip-permissions", bypass)

    def test_wrapper_names_recognised(self):
        self.assertTrue(cd.is_wrapper_path("/x/claude-wrapper"))
        self.assertTrue(cd.is_wrapper_path("/x/agent-acp"))
        self.assertFalse(cd.is_wrapper_path("/x/versions/2.0.0"))


class TestPermissionPolicy(ConfigTestCase):
    def test_defaults_to_dont_ask_without_config_fields(self):
        perms = cd.resolve_permissions({"providers": {}})
        self.assertEqual(perms["permission_mode"], "dontAsk")
        self.assertFalse(perms["workspace_write"])
        self.assertEqual(perms["allowed_tools"], [])
        self.assertEqual(perms["disallowed_tools"], [])
        self.assertFalse(perms["allow_dangerously_skip_permissions"])

    def test_workspace_write_keeps_dont_ask_and_preserves_explicit_disallowed_tools(self):
        cfg = {
            "workspace_write": True,
            "extra_disallowed_tools": ["mcp__demo__delete_item"],
        }
        perms = cd.resolve_permissions(cfg)
        self.assertEqual(perms["permission_mode"], "dontAsk")
        self.assertTrue(perms["workspace_write"])
        self.assertEqual(perms["disallowed_tools"], ["mcp__demo__delete_item"])

    def test_read_only_overrides_workspace_write_and_bypass_and_keeps_explicit_rules(self):
        cfg = {"workspace_write": True, "extra_disallowed_tools": ["mcp__demo__delete_item"]}
        perms = cd.resolve_permissions(cfg, cli_read_only=True)
        self.assertEqual(perms["permission_mode"], "dontAsk")
        self.assertFalse(perms["workspace_write"])
        self.assertEqual(perms["disallowed_tools"], ["mcp__demo__delete_item"])

        bypass_cfg = {"permission_mode": "bypassPermissions"}
        perms_ro = cd.resolve_permissions(bypass_cfg, cli_read_only=True)
        self.assertEqual(perms_ro["permission_mode"], "dontAsk")
        self.assertFalse(perms_ro["workspace_write"])

    def test_read_only_conflicts_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.resolve_permissions({}, cli_read_only=True, cli_workspace_write=True)
        with self.assertRaises(cd.DispatchError):
            cd.resolve_permissions({}, cli_read_only=True, cli_mode="bypassPermissions")

    def test_workspace_write_rules_scopes_target_dir_and_rejects_root(self):
        rules = cd.workspace_write_rules(self._td.name)
        real = os.path.realpath(self._td.name).rstrip("/")
        self.assertIn(f"Write(/{real}/**)", rules)
        self.assertIn(f"Edit(/{real}/**)", rules)
        with self.assertRaises(cd.DispatchError):
            cd.workspace_write_rules("/")

    def test_allowed_tools_merged_and_omitted_in_bypass(self):
        cfg = {
            "allowed_tools": ["Bash(pytest *)"],
            "extra_allowed_tools": ["Bash(ruff check *)", "Bash(pytest *)"],
        }
        perms = cd.resolve_permissions(cfg, cli_allowed=["Bash(go test *)"])
        self.assertEqual(
            perms["allowed_tools"],
            ["Bash(pytest *)", "Bash(ruff check *)", "Bash(go test *)"],
        )
        bypass = cd.resolve_permissions(cfg, cli_mode="bypassPermissions",
                                        cli_allowed=["Bash(go test *)"])
        self.assertEqual(bypass["allowed_tools"], [])

    def test_invalid_workspace_write_type_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.resolve_permissions({"workspace_write": "yes"})

    def test_legacy_guardrails_setting_adds_no_rules(self):
        perms = cd.resolve_permissions({"guardrails": True, "workspace_write": True})
        self.assertEqual(perms["disallowed_tools"], [])

    def test_config_bypass_merges_only_explicit_disallowed_tools(self):
        cfg = {
            "permission_mode": "bypassPermissions",
            "disallowed_tools": ["Bash(git push *)"],
            "extra_disallowed_tools": ["mcp__demo__delete_item", "Bash(git push *)"],
        }
        perms = cd.resolve_permissions(cfg)
        self.assertEqual(perms["permission_mode"], "bypassPermissions")
        self.assertEqual(perms["disallowed_tools"], ["Bash(git push *)", "mcp__demo__delete_item"])

    def test_cli_permission_mode_overrides_config(self):
        cfg = {"permission_mode": "bypassPermissions"}
        perms = cd.resolve_permissions(cfg, cli_mode="dontAsk")
        self.assertEqual(perms["permission_mode"], "dontAsk")
        self.assertEqual(perms["disallowed_tools"], [])

    def test_cli_extra_disallowed_tools_appended(self):
        cfg = {"permission_mode": "bypassPermissions"}
        perms = cd.resolve_permissions(cfg, cli_disallowed=["Bash(curl *)"])
        self.assertEqual(perms["disallowed_tools"], ["Bash(curl *)"])

    def test_invalid_config_permission_mode_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.resolve_permissions({"permission_mode": "unsafe"})

    def test_empty_disallowed_tools_accepted_for_bypass(self):
        perms = cd.resolve_permissions({"permission_mode": "bypassPermissions",
                                        "disallowed_tools": []})
        self.assertEqual(perms["disallowed_tools"], [])

    def test_invalid_disallowed_tools_entry_rejected(self):
        for bad in ("not-a-list", [""], ["   "], ["Bash(a)\nBash(b)"]):
            with self.subTest(bad=bad):
                with self.assertRaises(cd.DispatchError):
                    cd.resolve_permissions({"disallowed_tools": bad})

    def test_invalid_allow_skip_type_rejected(self):
        with self.assertRaises(cd.DispatchError):
            cd.resolve_permissions({"allow_dangerously_skip_permissions": "yes"})


class TestCliFlagPlacement(ConfigTestCase):
    def test_start_accepts_permission_mode_after_subcommand(self):
        cfg_path = self.home.write_config()
        captured = {}

        def fake_run(argv, cwd, provider):
            captured["argv"] = argv
            return 0

        with mock.patch.dict(os.environ, {"CC_DISPATCH_CONFIG": cfg_path}), \
             mock.patch.object(cd, "resolve_binary", return_value="/bin/claude"), \
             mock.patch.object(cd, "_run", side_effect=fake_run):
            rc = cd.main(["start", "--permission-mode", "bypassPermissions",
                          "--disallowed-tool", "Bash(curl *)",
                          self._td.name, "w1", "do work"])
        self.assertEqual(rc, 0)
        argv = captured["argv"]
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "bypassPermissions")
        self.assertIn("Bash(curl *)", argv)
        self.assertNotIn("Bash(git push *)", argv)

    def test_resume_accepts_bg_and_mode_after_subcommand(self):
        cfg_path = self.home.write_config()
        self.home.write_transcript("sid-bg", self._td.name)
        captured = {}

        def fake_run(argv, cwd, provider):
            captured["argv"] = argv
            return 0

        with mock.patch.dict(os.environ, {"CC_DISPATCH_CONFIG": cfg_path}), \
             mock.patch.object(cd, "projects_root", return_value=self.home.projects), \
             mock.patch.object(cd, "is_session_running", return_value=False), \
             mock.patch.object(cd, "resolve_binary", return_value="/bin/claude"), \
             mock.patch.object(cd, "_run", side_effect=fake_run):
            rc = cd.main(["resume", "--bg", "--permission-mode", "bypassPermissions",
                          "sid-bg", self._td.name, "continue"])
        self.assertEqual(rc, 0)
        argv = captured["argv"]
        self.assertEqual(argv[:4], ["/bin/claude", "--bg", "--resume", "sid-bg"])
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "bypassPermissions")
        self.assertNotIn("--disallowedTools", argv)
        self.assertEqual(argv[-1], "continue")

    def test_start_workspace_write_and_read_only_cli_flags(self):
        cfg_path = os.path.join(self._td.name, "ws.json")
        with open(cfg_path, "w") as f:
            json.dump({
                "workspace_write": True,
                "providers": {"default": {
                    "base_url": PLACEHOLDER_BASE,
                    "auth_token": "tok-placeholder",
                    "model": "model-placeholder",
                }},
            }, f)
        captured = []

        def fake_run(argv, cwd, provider):
            captured.append(argv)
            return 0

        with mock.patch.dict(os.environ, {"CC_DISPATCH_CONFIG": cfg_path}), \
             mock.patch.object(cd, "resolve_binary", return_value="/bin/claude"), \
             mock.patch.object(cd, "_run", side_effect=fake_run):
            self.assertEqual(cd.main(["start", self._td.name, "w-code", "implement"]), 0)
            self.assertEqual(cd.main(["start", "--read-only", self._td.name, "w-ro", "review"]), 0)
        real = os.path.realpath(self._td.name).rstrip("/")
        code_argv, ro_argv = captured
        self.assertEqual(code_argv[code_argv.index("--permission-mode") + 1], "dontAsk")
        self.assertIn("--allowedTools", code_argv)
        self.assertIn(f"Write(/{real}/**)", code_argv)
        self.assertIn(f"Edit(/{real}/**)", code_argv)
        self.assertNotIn("--disallowedTools", code_argv)
        self.assertEqual(code_argv[-2:], ["w-code", "implement"])

        self.assertEqual(ro_argv[ro_argv.index("--permission-mode") + 1], "dontAsk")
        self.assertNotIn("--allowedTools", ro_argv)
        self.assertNotIn("--disallowedTools", ro_argv)
        self.assertEqual(ro_argv[-2:], ["w-ro", "review"])

    def test_resume_bg_workspace_write_terminates_allowed_tools_before_prompt(self):
        cfg_path = self.home.write_config()
        self.home.write_transcript("sid-ws", self._td.name)
        captured = {}

        def fake_run(argv, cwd, provider):
            captured["argv"] = argv
            return 0

        with mock.patch.dict(os.environ, {"CC_DISPATCH_CONFIG": cfg_path}), \
             mock.patch.object(cd, "projects_root", return_value=self.home.projects), \
             mock.patch.object(cd, "is_session_running", return_value=False), \
             mock.patch.object(cd, "resolve_binary", return_value="/bin/claude"), \
             mock.patch.object(cd, "_run", side_effect=fake_run):
            rc = cd.main(["resume", "--bg", "--workspace-write",
                          "sid-ws", self._td.name, "now implement"])
        self.assertEqual(rc, 0)
        argv = captured["argv"]
        real = os.path.realpath(self._td.name).rstrip("/")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertIn(f"Write(/{real}/**)", argv)
        self.assertIn(f"Edit(/{real}/**)", argv)
        self.assertNotIn("--disallowedTools", argv)
        self.assertEqual(argv[-2:], ["--", "now implement"])


class TestPreflight(ConfigTestCase):
    sender = "11111111-1111-4111-8111-111111111111"
    target = "22222222-2222-4222-8222-222222222222"
    message_id = "33333333-3333-4333-8333-333333333333"

    def setUp(self):
        super().setUp()
        self.worktree = os.path.join(self._td.name, "example-worktree")
        os.mkdir(self.worktree)
        self.sender_log = Path(self.home.write_transcript(self.sender, self._td.name))
        self.target_log = Path(self.home.write_transcript(self.target, self.worktree))
        for session_id, path, mode, cwd in (
            (self.sender, self.sender_log, "acceptEdits", self._td.name),
            (self.target, self.target_log, "bypassPermissions", self.worktree),
        ):
            self.append(path, session_id, type="user", cwd=cwd)
            self.append(path, session_id, type="permission-mode", permissionMode=mode)

    def append(self, path, session_id, **record):
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(record, sessionId=session_id)) + "\n")

    def preflight(self, directory=None, *options):
        out = io.StringIO()
        with mock.patch.object(cd, "claude_home", return_value=self._td.name), \
             mock.patch.object(cd, "load_config", side_effect=AssertionError), \
             mock.patch.object(cd.subprocess, "run", side_effect=AssertionError), \
             redirect_stdout(out):
            rc = cd.main(["preflight", directory or self.worktree, "--from", self.sender[:8],
                          "--to", self.target, *options])
        self.assertEqual(rc, 0)
        return out.getvalue()

    def notice(self, reason, message_id):
        self.append(
            self.sender_log, self.sender, type="queue-operation", operation="enqueue",
            content=f"[Cross-session delivery notice] Your message to another session was "
                    f"{reason} (recipient: uds:/tmp/example.sock; msg_id: {message_id}).",
        )

    def test_reports_recorded_modes_and_directory_match(self):
        out = self.preflight()
        self.assertIn("acceptEdits / prompting", out)
        self.assertIn("bypassPermissions / bypass", out)
        self.assertIn("双方权限档不同", out)
        self.assertIn("与接收端 cwd 匹配", out)
        self.assertIn("与接收端 cwd 不匹配", self.preflight(self._td.name))
        self.append(self.target_log, self.target, type="permission-mode", permissionMode="plan")
        out = self.preflight()
        self.assertIn("plan / 未知", out)
        self.assertNotIn("双方权限档不同", out)

    def test_reports_legacy_mode_and_different_registry_directory(self):
        self.target_log.write_text("", encoding="utf-8")
        self.append(self.target_log, self.target, type="user",
                    cwd=self.worktree, permissionMode="dontAsk")
        registry = Path(self._td.name) / "sessions"
        registry.mkdir()
        (registry / "100.json").write_text(json.dumps({
            "sessionId": self.target, "cwd": self._td.name, "updatedAt": 100,
        }), encoding="utf-8")
        out = self.preflight()
        self.assertIn("dontAsk / prompting", out)
        self.assertIn(f"登记目录 {self._td.name}", out)
        self.assertIn("与接收端 cwd 匹配", out)

    def test_preflight_uses_latest_mode_and_reports_native_denial_source(self):
        self.append(self.target_log, self.target, type="user", permissionMode="acceptEdits")
        self.append(self.target_log, self.target, type="user",
                    permissionDecision={"decision": "reject", "reasonCode": "mode:dontAsk"})
        self.append(self.target_log, self.target, type="user",
                    timestamp="2026-01-01T12:00:00.123Z",
                    permissionDecision={"decision": "reject", "reasonCode": "rule:cliArg"},
                    toolUseResult="private tool arguments")
        self.append(self.target_log, self.target, type="user", isSidechain=True,
                    permissionMode="bypassPermissions",
                    permissionDecision={"decision": "reject", "reasonCode": "rule:userSettings"})
        out = self.preflight()
        self.assertIn(f"{self.target}  acceptEdits / prompting", out)
        self.assertIn("最近记录的工具拒绝 rule:cliArg（2026-01-01T12:00:00.123Z，JSONL 第", out)
        self.assertNotIn("mode:dontAsk", out)
        self.assertNotIn("rule:userSettings", out)
        self.assertNotIn("private tool arguments", out)

    def test_preflight_reports_sender_receipt_when_target_transcript_is_missing(self):
        self.notice("held by that session", self.message_id)
        self.target_log.unlink()
        out, error = io.StringIO(), io.StringIO()
        with mock.patch.object(cd, "claude_home", return_value=self._td.name), \
             redirect_stdout(out), redirect_stderr(error):
            rc = cd.main(["preflight", self.worktree, "--from", self.sender,
                          "--to", self.target, "--message-id", self.message_id])
        self.assertEqual(rc, 2)
        self.assertIn(f"{self.message_id}  待审批", out.getvalue())
        self.assertIn("找不到 transcript", error.getvalue())

    def test_preflight_uses_current_session_and_unique_registered_name(self):
        registry = Path(self._td.name) / "sessions"
        registry.mkdir()
        (registry / "100.json").write_text(json.dumps({
            "sessionId": self.target, "name": "example-worker", "cwd": self.worktree,
        }), encoding="utf-8")
        args = ["preflight", self.worktree, "--to-name", "example-worker"]
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": self.sender}), \
             mock.patch.object(cd, "claude_home", return_value=self._td.name), \
             mock.patch.object(cd.subprocess, "run", side_effect=AssertionError), \
             redirect_stdout(out):
            self.assertEqual(cd.main(args), 0)
            (registry / "101.json").write_text(json.dumps({
                "sessionId": self.sender, "name": "example-worker",
            }), encoding="utf-8")
            error = io.StringIO()
            with redirect_stderr(error):
                self.assertEqual(cd.main(args), 2)
        self.assertIn(f"发送端 {self.sender}", out.getvalue())
        self.assertIn(f"接收端 {self.target}", out.getvalue())
        self.assertIn("名称对应多个会话", error.getvalue())

    def test_default_resume_reports_drift_before_launch_and_keeps_permissions(self):
        cfg_path = self.home.write_config()
        self.append(self.target_log, self.target, type="user", cwd=self._td.name)
        self.append(self.sender_log, self.sender, type="permission-mode",
                    permissionMode="bypassPermissions")
        warnings = io.StringIO()

        def fake_run(argv, cwd, provider):
            self.assertIn("与目标 worktree", warnings.getvalue())
            self.assertIn("旧会话 bypassPermissions / bypass", warnings.getvalue())
            self.assertIn("发送端 bypassPermissions / bypass", warnings.getvalue())
            self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
            self.assertEqual(argv[argv.index("--resume") + 1], self.target)
            self.assertEqual(cwd, self.worktree)
            return 0

        with mock.patch.dict(os.environ, {
            "CC_DISPATCH_CONFIG": cfg_path, "CLAUDE_CODE_SESSION_ID": self.sender,
        }), mock.patch.object(cd, "claude_home", return_value=self._td.name), \
             mock.patch.object(cd, "is_session_running", return_value=False), \
             mock.patch.object(cd, "resolve_binary", return_value="/bin/claude"), \
             mock.patch.object(cd, "_run", side_effect=fake_run) as run, \
             redirect_stderr(warnings):
            rc = cd.main(["resume", self.target[:6], self.worktree, "continue"])
        self.assertEqual(rc, 0)
        run.assert_called_once()

    def test_tracks_each_delivery_notice_after_inbox_ack(self):
        options = (self.worktree, "--message-id", self.message_id)
        self.append(self.sender_log, self.sender, type="user", toolUseResult={
            "msg_id": self.message_id, "success": True,
            "message": "Example message; in that session's inbox, not yet read by its Claude",
        })
        inbox = self.preflight(*options)
        self.assertIn("已入箱（尚无已读回执）", inbox)
        self.assertNotIn("停止等待回复", inbox)

        peer = {"kind": "peer", "msg_id": self.message_id}
        self.append(self.target_log, self.target, type="queue-operation", operation="enqueue",
                    content=self.message_id)
        for session, origin, is_sidechain in (
            (self.target, dict(peer, msg_id=self.sender), False),
            (self.target, dict(peer, kind="user"), False),
            (self.target, peer, True),
            (self.sender, peer, False),
        ):
            self.append(self.target_log, session, type="attachment", isSidechain=is_sidechain,
                        attachment={"type": "queued_command", "origin": origin,
                                    "prompt": self.message_id})
        self.assertIn("已入箱（尚无已读回执）", self.preflight(*options))
        self.append(self.target_log, self.target, type="attachment",
                    attachment={"type": "queued_command", "origin": peer})
        delivered = self.preflight(*options)
        self.assertIn("已投递（接收端日志确认）", delivered)
        self.assertNotIn("已入箱", delivered)
        self.assertNotIn("停止等待回复", delivered)

        self.notice("held by that session", self.message_id)
        self.notice("not approved before expiry", self.target)
        held = self.preflight(*options)
        self.assertIn("待审批", held)
        self.assertIn("停止等待回复，保留回执，不自动重发", held)
        self.notice("not approved before expiry", self.message_id)
        expired = self.preflight(*options)
        self.assertIn("已过期", expired)
        self.assertIn("停止等待回复，保留回执，不自动重发", expired)
        self.notice("refused by that session", self.message_id)
        self.assertIn("已拒绝", self.preflight(*options))
        self.notice("approved and released to that session", self.message_id)
        self.assertIn("已批准投递", self.preflight(*options))
        self.assertIn("未知（无可识别回执）", self.preflight(
            self.worktree, "--message-id", self.sender,
        ))


if __name__ == "__main__":
    unittest.main()
