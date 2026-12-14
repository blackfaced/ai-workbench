import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True

HOOK = Path(__file__).with_name('mcp_confirm.py')
SPEC = importlib.util.spec_from_file_location('mcp_confirm_hook', HOOK)
hook_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hook_module)


def decide(tool, payload):
    event = {'tool_name': tool, 'tool_input': payload, 'hook_event_name': 'PreToolUse'}
    stdout = io.StringIO()
    with mock.patch.object(hook_module.sys, 'stdin', io.StringIO(json.dumps(event))), \
         contextlib.redirect_stdout(stdout):
        rc = hook_module.main()
    if rc != 0:
        raise AssertionError(f'mcp_confirm.main() exited with {rc}')
    raw = stdout.getvalue()
    return json.loads(raw)['hookSpecificOutput']['permissionDecision'] if raw else None


def invoke_cli(raw_input):
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        env = dict(
            os.environ,
            HOME=directory,
            XDG_CONFIG_HOME=str(home / '.config'),
            XDG_DATA_HOME=str(home / '.local/share'),
            XDG_STATE_HOME=str(home / '.local/state'),
            GIT_CONFIG_GLOBAL=str(home / '.gitconfig'),
            PYTHONDONTWRITEBYTECODE='1',
        )
        return subprocess.run([sys.executable, '-B', str(HOOK)], input=raw_input, text=True,
                              capture_output=True, check=True, env=env)


class McpConfirmTests(unittest.TestCase):
    def test_sending_messages_defers_to_client(self):
        for tool, payload in [
            ('mcp__lark__send_message', {'text': 'hello'}),
            ('mcp__feishu__im_v1_message_create', {'content': '{"text":"hello"}'}),
            ('mcp__lark__im_v1_message_reply', {'text': 'hello'}),
            ('mcp__lark__call', {'method': 'POST', 'path': '/im/v1/messages', 'body': {'text': 'hello'}}),
            ('mcp__other__sendMessage', {'text': 'hello'}),
        ]:
            with self.subTest(tool=tool):
                self.assertIsNone(decide(tool, payload))

    def test_system_mentions_defer_to_client(self):
        for tool, payload in [
            ('mcp__tracker__create_comment', {'body': 'Please review @someone'}),
            ('mcp__tracker__update_issue', {'description': '<at user_id="u1">Person</at>'}),
            ('mcp__tracker__post_comment', {'body': '<@U123> please review'}),
            ('mcp__tracker__create_comment', {'body': json.dumps({'tag': 'at', 'user_id': 'u1'})}),
            ('mcp__tracker__create_comment', {'content': [{'type': 'mention', 'id': 'u1'}]}),
            ('mcp__tracker__call', {'method': 'POST', 'path': '/comments', 'body': {'mentions': ['u1']}}),
            ('mcp__tracker__mention_user', {'user_id': 'u1'}),
            ('mcp__tracker__update_issue', {'notify_user_ids': ['u1']}),
        ]:
            with self.subTest(tool=tool):
                self.assertIsNone(decide(tool, payload))

    def test_other_calls_keep_normal_permissions(self):
        for tool, payload in [
            ('mcp__lark__im_v1_message_get', {'message_id': 'm1'}),
            ('mcp__lark__search_messages', {'query': 'send message to @someone'}),
            ('mcp__tracker__search', {'query': '@someone'}),
            ('mcp__tracker__create_issue', {'description': 'Contact person@example.com'}),
            ('mcp__tracker__create_comment', {'body': 'ordinary update'}),
            ('mcp__memory__search_graph', {'query': 'example'}),
            ('Bash', {'command': 'echo hello'}),
        ]:
            with self.subTest(tool=tool):
                self.assertIsNone(decide(tool, payload))

    def test_malformed_event_defers(self):
        result = invoke_cli('{')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, '')

    def test_real_cli_protocol_defers_for_messages_mentions_and_other_calls(self):
        for tool, payload in [
            ('mcp__lark__send_message', {'text': 'hello'}),
            ('mcp__tracker__create_comment', {'body': 'Please review @someone'}),
            ('mcp__lark__im_v1_message_get', {'message_id': 'm1'}),
        ]:
            with self.subTest(tool=tool):
                event = {'tool_name': tool, 'tool_input': payload, 'hook_event_name': 'PreToolUse'}
                result = invoke_cli(json.dumps(event))
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, '')


if __name__ == '__main__':
    unittest.main()
