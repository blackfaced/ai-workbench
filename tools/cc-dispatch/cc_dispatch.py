#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨目录派发 Claude Code 后台会话。

问题背景
--------
`claude --bg` 的 worker 由常驻 daemon 拉起。daemon 在**首次启动时**继承启动它的
那个进程的环境变量，之后所有 worker 复用同一份。如果 daemon 是从一个把
`ANTHROPIC_BASE_URL` 指向本地转发代理的 shell 里启动的，那么：

  1. 该代理端口随原进程退出而失效；
  2. daemon 仍然把这个已死地址传给每一个新 worker；
  3. worker 表现为 `Connection refused (ECONNREFUSED)` 无限重试，零输出。

这不是某个客户端或某个代理的特例。任何"本地中转代理 + daemon 复用"的组合都会
中招。因此派发时必须显式给出长期有效的 provider 配置，而不是继承。

第二个风险是续跑跑错仓：把 A 仓的会话在 B 仓目录 resume，CLI 不报错，会话会
静默在 B 仓里运行——它以为自己还在 A 仓。本工具在续跑前核验 session 归属。

配置
----
所有环境相关值从配置文件读，代码里不写死任何地址。查找顺序：

  1. `$CC_DISPATCH_CONFIG`
  2. `<repo>/tools/cc-dispatch/config.json`（本机，已 gitignore）
  3. `~/.claude/dispatch/config.json`

最小配置：

  {"providers": {"default": {
      "base_url": "https://<your-gateway>/api",
      "auth_token": "<token>",
      "model": "<model-id>"
  }}}

auth_token 也可以用 `auth_token_env` 指定从环境变量读，避免明文落盘。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# 必须剥掉的环境变量。
#
# 前 8 个：daemon 会把它们传染给 worker，指向可能已失效的本地代理。
# 后 3 个：会把 worker 挂到父会话的 messaging socket 上，导致跨会话消息串流。
STRIP_ENV = (
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS",
)

# 后台会话没有终端，遇到权限确认弹窗会永久 waiting。
# 未在配置文件里显式指定时，内置兜底为 dontAsk：需要授权的动作直接拒绝而非卡死。
DEFAULT_PERMISSION_MODE = "dontAsk"
PERMISSION_MODES = ("dontAsk", "acceptEdits", "bypassPermissions", "plan")
DEFAULT_MODEL_PROBE_TIMEOUT_SECONDS = 8.0

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOCAL_CONFIG = os.path.join(REPO_ROOT, "tools", "cc-dispatch", "config.json")
USER_CONFIG = os.path.join(os.path.expanduser("~"), ".claude", "dispatch", "config.json")


class DispatchError(Exception):
    """可直接展示给用户的失败，不含凭据。"""


# ------------------------------------------------------------------ 配置

def config_paths() -> list:
    """按优先级列出候选配置文件路径。"""
    paths = []
    env_path = os.environ.get("CC_DISPATCH_CONFIG")
    if env_path:
        paths.append(env_path)
    paths.extend([LOCAL_CONFIG, USER_CONFIG])
    return paths


def load_config(path: str | None = None) -> dict:
    """读配置。显式给 path 时只读那一个，便于测试。"""
    if path:
        return _read_config_file(path)
    for candidate in config_paths():
        if os.path.isfile(candidate):
            return _read_config_file(candidate)
    raise DispatchError(
        "找不到配置文件。请创建以下任一路径：\n  "
        + "\n  ".join(config_paths())
        + "\n格式见 tools/cc-dispatch/README.md"
    )


def _read_config_file(path: str) -> dict:
    try:
        with open(path) as f:
            cfg = json.load(f)
    except FileNotFoundError:
        raise DispatchError(f"配置文件不存在：{path}")
    except json.JSONDecodeError as exc:
        raise DispatchError(f"配置文件不是合法 JSON：{path}（{exc.msg}）")
    if not isinstance(cfg, dict):
        raise DispatchError(f"配置文件顶层必须是对象：{path}")
    return cfg


def _validate_env_map(value, field_name: str) -> dict:
    if not isinstance(value, dict):
        raise DispatchError(f"{field_name} 必须是键值对象")
    out = {}
    for k, v in value.items():
        if not isinstance(k, str) or not k.strip() or not isinstance(v, str):
            raise DispatchError(f"{field_name} 的键和值都必须是字符串")
        if any(ch in k or ch in v for ch in "\r\n\x00"):
            raise DispatchError(f"{field_name} 包含非法控制字符")
        out[k] = v
    return out


def resolve_provider(config: dict, name: str = "default") -> dict:
    """取一个 provider 的配置，并把 auth_token_env 解析成实际值。"""
    providers = config.get("providers") or {}
    if name not in providers:
        known = ", ".join(sorted(providers)) or "(空)"
        raise DispatchError(f"配置里没有 provider {name!r}；可用：{known}")
    p = dict(providers[name])

    base = (p.get("base_url") or "").strip()
    if not base:
        raise DispatchError(f"provider {name!r} 缺少 base_url")
    allow_loopback = p.get("allow_loopback", False)
    if not isinstance(allow_loopback, bool):
        raise DispatchError(f"provider {name!r} 的 allow_loopback 必须是布尔值")
    if _is_loopback(base) and not allow_loopback:
        raise DispatchError(
            f"provider {name!r} 的 base_url 指向本机端口（{base}）。\n"
            "本机转发代理的端口随其宿主进程退出而失效，不能用于后台会话。\n"
            "请改成长期可达的网关地址；若指向本机常驻桥接守护进程，请在该 provider 中显式设置 \"allow_loopback\": true。"
        )

    token = (p.get("auth_token") or "").strip()
    token_from_env = False
    if not token:
        env_name = (p.get("auth_token_env") or "").strip()
        if not env_name:
            raise DispatchError(
                f"provider {name!r} 需要 auth_token 或 auth_token_env"
            )
        token = (os.environ.get(env_name) or "").strip()
        if not token:
            raise DispatchError(
                f"provider {name!r} 的 auth_token_env={env_name}，"
                "但该环境变量为空或未设置"
            )
        token_from_env = True

    model = (p.get("model") or "").strip()
    raw_priority = p.get("model_priority")
    model_priority = (
        _dedupe(_validate_tool_rules(raw_priority, f"provider {name!r} 的 model_priority"))
        if raw_priority is not None else []
    )
    if not model and model_priority:
        model = model_priority[0]
    probe_timeout = p.get("model_probe_timeout_seconds", DEFAULT_MODEL_PROBE_TIMEOUT_SECONDS)
    if (isinstance(probe_timeout, bool)
            or not isinstance(probe_timeout, (int, float))
            or not 0.5 <= float(probe_timeout) <= 120.0):
        raise DispatchError(
            f"provider {name!r} 的 model_probe_timeout_seconds 必须是 0.5~120 之间的数字"
        )
    probe_timeout = float(probe_timeout)
    extra_env = (
        _validate_env_map(p["env"], f"provider {name!r} 的 env")
        if p.get("env") is not None else {}
    )
    settings_file = p.get("settings_file")
    if settings_file is not None:
        if not isinstance(settings_file, str) or not settings_file.strip():
            raise DispatchError(f"provider {name!r} 的 settings_file 必须是非空字符串")
        settings_file = settings_file.strip()
    settings = p.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise DispatchError(f"provider {name!r} 的 settings 必须是对象")
    if settings_file and settings is not None:
        raise DispatchError(f"provider {name!r} 不能同时设置 settings_file 和 settings")
    override_settings = p.get("override_settings", settings is not None)
    if not isinstance(override_settings, bool):
        raise DispatchError(f"provider {name!r} 的 override_settings 必须是布尔值")
    if settings_file and p.get("override_settings") is True:
        raise DispatchError(f"provider {name!r} 不能同时设置 settings_file 和 override_settings")

    return {
        "name": name,
        "base_url": base,
        "auth_token": token,
        "model": model,
        "model_priority": model_priority,
        "model_probe_timeout_seconds": probe_timeout,
        "allow_loopback": allow_loopback,
        "env": extra_env,
        "settings_file": settings_file,
        "settings": settings,
        "override_settings": override_settings,
        "token_from_env": token_from_env,
    }


def probe_model(base_url: str, auth_token: str, model: str,
                timeout: float = DEFAULT_MODEL_PROBE_TIMEOUT_SECONDS) -> tuple:
    """用极小请求探测指定模型当前是否可快速响应（未排队/未限流）。"""
    import time
    import urllib.error
    import urllib.request

    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/v1/messages"):
        endpoint = endpoint + "/v1/messages"
    body = json.dumps({
        "model": model,
        "max_tokens": 1,
        "messages": [{"role": "user", "content": "OK"}],
    }).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {auth_token}",
            "x-api-key": auth_token,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            elapsed = time.monotonic() - started
            if resp.status != 200:
                return False, f"HTTP {resp.status}"
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                return False, "invalid JSON"
            if isinstance(data, dict) and data.get("type") == "error":
                return False, "API error"
            return True, f"{elapsed:.1f}s"
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            exc.close()
        except Exception:
            pass
        return False, f"HTTP {code}"
    except Exception as exc:
        reason = redact(str(exc), [auth_token]).strip()
        if "timed out" in reason.lower():
            return False, f"timeout>{timeout:g}s"
        return False, (reason[:60] or exc.__class__.__name__)


def select_provider_model(provider: dict,
                          cli_model: str | None = None,
                          probe_fn=None) -> tuple:
    """按 CLI --model 或 provider.model_priority 选出首个可用且不排队的模型。"""
    if cli_model is not None:
        cleaned = cli_model.strip()
        if not cleaned or any(ch in cleaned for ch in "\r\n\x00"):
            raise DispatchError(f"无效的 --model：{cli_model!r}")
        return dict(provider, model=cleaned), []

    candidates = list(provider.get("model_priority") or [])
    if not candidates:
        return dict(provider), []

    fn = probe_fn or probe_model
    timeout = provider.get("model_probe_timeout_seconds", DEFAULT_MODEL_PROBE_TIMEOUT_SECONDS)
    results = []
    for candidate in candidates:
        ok, detail = fn(provider["base_url"], provider["auth_token"], candidate, timeout)
        results.append((candidate, bool(ok), detail))
        if ok:
            return dict(provider, model=candidate), results

    fallback = provider.get("model") or candidates[0]
    return dict(provider, model=fallback), results


def _format_probe_summary(selected_model: str, results: list) -> str:
    if not results:
        return ""
    matched = [item for item in results if item[1]]
    skipped = [f"{m}={detail}" for m, ok, detail in results if not ok]
    if matched:
        winner, _, elapsed = matched[0]
        if skipped:
            return f"cc-dispatch: 已选模型 {winner}（{elapsed}；跳过：{', '.join(skipped)}）"
        return f"cc-dispatch: 已选模型 {winner}（{elapsed}）"
    return f"cc-dispatch: 所有候选模型探测失败（{', '.join(skipped)}），回退使用 {selected_model}"


def _safe_provider_slug(name: str) -> str:
    slug = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in name).strip("._-")
    return slug or "default"


def materialize_provider_settings(provider: dict, state_dir: str | None = None) -> str | None:
    """生成或返回持久化 --settings 文件，覆盖 ~/.claude/settings.json 的 env/model。

    通过 0600 文件而非内联 JSON 传参，避免凭据出现在 argv、ps 与 daemon roster 中；
    文件名带选中模型 slug，避免多并发会话选用不同模型时互相覆盖。
    """
    if provider.get("settings_file"):
        path = os.path.abspath(os.path.expanduser(provider["settings_file"]))
        if not os.path.isfile(path):
            raise DispatchError(f"provider settings_file 不存在：{path}")
        return path
    if not provider.get("override_settings") and not provider.get("settings"):
        return None

    payload = json.loads(json.dumps(provider.get("settings") or {}))
    env_map = dict(payload.get("env") or {})
    env_map.update(provider.get("env") or {})
    env_map["ANTHROPIC_BASE_URL"] = provider["base_url"]
    env_map.setdefault("ANTHROPIC_API_KEY", "")
    if not provider.get("token_from_env"):
        env_map["ANTHROPIC_AUTH_TOKEN"] = provider["auth_token"]
    if provider.get("model"):
        env_map["ANTHROPIC_MODEL"] = provider["model"]
        env_map["ANTHROPIC_DEFAULT_MODEL"] = provider["model"]
        payload["model"] = provider["model"]
    payload["env"] = env_map

    target_dir = state_dir or os.path.join(claude_home(), "dispatch", "generated")
    os.makedirs(target_dir, mode=0o700, exist_ok=True)
    slug = _safe_provider_slug(provider.get("name", "default"))
    if provider.get("model"):
        slug = f"{slug}--{_safe_provider_slug(provider['model'])}"
    target = os.path.join(target_dir, f"{slug}.settings.json")
    tmp = f"{target}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


_LOOPBACK_HOSTS = (
    "127.0.0.1", "localhost", "0.0.0.0", "[::1]", "::1",
    "host.docker.internal", "host.containers.internal",
)


def _is_loopback(url: str) -> bool:
    """判断地址是否只在本机可达。

    这类地址活不过宿主进程，不能用于后台会话。兼容有 scheme、无 scheme、
    带端口和不带端口几种写法，避免文档承诺强于实现。
    """
    lowered = url.strip().lower()
    for prefix in ("http://", "https://"):
        if lowered.startswith(prefix):
            lowered = lowered[len(prefix):]
            break
    # 去掉路径，只留 host[:port]
    host = lowered.split("/", 1)[0]
    # IPv6 带方括号时保留括号
    if host.startswith("["):
        host = host.split("]", 1)[0] + "]"
    else:
        host = host.rsplit(":", 1)[0] if ":" in host else host
    return host in _LOOPBACK_HOSTS or host.startswith("127.")


def redact(text: str, secrets) -> str:
    """把已知敏感值从文本里抹掉。"""
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text


def _validate_tool_rules(value, field_name: str) -> list:
    if not isinstance(value, (list, tuple)):
        raise DispatchError(f"{field_name} 必须是字符串列表")
    rules = []
    for item in value:
        if not isinstance(item, str):
            raise DispatchError(f"{field_name} 的每一项都必须是字符串")
        cleaned = item.strip()
        if not cleaned or any(ch in cleaned for ch in "\r\n\x00"):
            raise DispatchError(f"{field_name} 包含空项或换行控制字符")
        rules.append(cleaned)
    return rules


def _dedupe(items) -> list:
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def workspace_write_rules(directory: str) -> list:
    """为目标目录生成路径限定的 Write/Edit 白名单规则（供 dontAsk 下安全写入）。"""
    expanded = os.path.abspath(os.path.expanduser(directory)).rstrip("/")
    resolved = _norm(directory)
    if not resolved or not expanded:
        raise DispatchError("workspace_write 不能对根目录 '/' 启用")
    rules = [f"Write(/{resolved}/**)", f"Edit(/{resolved}/**)"]
    if expanded != resolved:
        rules.extend([f"Write(/{expanded}/**)", f"Edit(/{expanded}/**)"])
    return rules


def _disallowed_tool_rules(disallowed_tools) -> list:
    if disallowed_tools is None:
        return []
    return _dedupe(_validate_tool_rules(disallowed_tools, "disallowed_tools"))


def resolve_permissions(config: dict,
                        cli_mode: str | None = None,
                        cli_disallowed: list | None = None,
                        cli_allow_skip: bool | None = None,
                        cli_workspace_write: bool | None = None,
                        cli_read_only: bool = False,
                        cli_allowed: list | None = None) -> dict:
    """解析权限模式、目标目录写白名单与显式工具规则。"""
    cfg_mode = config.get("permission_mode")
    if cfg_mode is not None:
        if not isinstance(cfg_mode, str) or cfg_mode not in PERMISSION_MODES:
            raise DispatchError(
                f"配置里的 permission_mode 无效：{cfg_mode!r}；"
                f"可选：{', '.join(PERMISSION_MODES)}"
            )
    if cli_mode is not None and cli_mode not in PERMISSION_MODES:
        raise DispatchError(
            f"无效的 --permission-mode：{cli_mode!r}；"
            f"可选：{', '.join(PERMISSION_MODES)}"
        )
    if cli_read_only:
        if cli_workspace_write is True:
            raise DispatchError("--read-only 不能与 --workspace-write 同时使用")
        if cli_mode is not None and cli_mode != "dontAsk":
            raise DispatchError("--read-only 只能配合 dontAsk，不能与非 dontAsk 的 --permission-mode 同时使用")

    mode = "dontAsk" if cli_read_only else (cli_mode or cfg_mode or DEFAULT_PERMISSION_MODE)

    cfg_ws_write = config.get("workspace_write", False)
    if not isinstance(cfg_ws_write, bool):
        raise DispatchError("配置里的 workspace_write 必须是布尔值")
    if cli_read_only or mode == "bypassPermissions":
        workspace_write = False
    elif cli_workspace_write is not None:
        workspace_write = cli_workspace_write
    else:
        workspace_write = cfg_ws_write

    cfg_allowed = config.get("allowed_tools")
    cfg_extra_allowed = config.get("extra_allowed_tools")
    allowed_base = (
        _validate_tool_rules(cfg_allowed, "allowed_tools")
        if cfg_allowed is not None else []
    )
    allowed_extra = (
        _validate_tool_rules(cfg_extra_allowed, "extra_allowed_tools")
        if cfg_extra_allowed is not None else []
    )
    allowed_cli = (
        _validate_tool_rules(cli_allowed, "--allowed-tool")
        if cli_allowed else []
    )
    allowed = (
        [] if mode == "bypassPermissions"
        else _dedupe(allowed_base + allowed_extra + allowed_cli)
    )

    base_rules = _disallowed_tool_rules(config.get("disallowed_tools"))
    extra_cfg = config.get("extra_disallowed_tools")
    extra_rules = (
        _validate_tool_rules(extra_cfg, "extra_disallowed_tools")
        if extra_cfg is not None else []
    )
    cli_rules = (
        _validate_tool_rules(cli_disallowed, "--disallowed-tool")
        if cli_disallowed else []
    )
    disallowed = _dedupe(base_rules + extra_rules + cli_rules)

    cfg_allow_skip = config.get("allow_dangerously_skip_permissions", False)
    if not isinstance(cfg_allow_skip, bool):
        raise DispatchError("配置里的 allow_dangerously_skip_permissions 必须是布尔值")
    allow_skip = bool(cli_allow_skip) or cfg_allow_skip

    return {
        "permission_mode": mode,
        "workspace_write": workspace_write,
        "allowed_tools": allowed,
        "disallowed_tools": disallowed,
        "allow_dangerously_skip_permissions": allow_skip,
    }


# ------------------------------------------------------------------ 会话归属

def claude_home() -> str:
    return os.path.join(os.path.expanduser("~"), ".claude")


def projects_root() -> str:
    return os.path.join(claude_home(), "projects")


def session_cwd(session_id: str, projects_root: str | None = None) -> str | None:
    """查一个 session 属于哪个工作目录。

    transcript 位于 `~/.claude/projects/<slug>/<session-id>.jsonl`，slug 是绝对
    路径把 / 换成 -。优先读 transcript 里的 cwd 字段，比反解 slug 可靠。
    """
    root = projects_root or globals()["projects_root"]()
    if not os.path.isdir(root):
        return None
    for slug in os.listdir(root):
        path = os.path.join(root, slug, f"{session_id}.jsonl")
        if not os.path.isfile(path):
            continue
        cwd = _read_cwd_field(path)
        if cwd:
            return cwd
        if slug.startswith("-"):
            return slug.replace("-", "/")
    return None


def _read_cwd_field(path: str) -> str | None:
    try:
        with open(path) as f:
            for _ in range(50):
                line = f.readline()
                if not line:
                    break
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict) and rec.get("cwd"):
                    return rec["cwd"]
    except OSError:
        return None
    return None


def _norm(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path)).rstrip("/")


def assert_resume_dir(session_id: str, target_dir: str,
                      projects_root: str | None = None) -> None:
    """续跑前确认 session 原本就在这个目录，否则拒绝。

    没有这道校验，把 A 仓的会话在 B 仓 resume 会静默在 B 仓执行——CLI 不报错，
    而会话的上下文仍然属于 A 仓。
    """
    owner = session_cwd(session_id, projects_root)
    if owner is None:
        raise DispatchError(
            f"找不到 session {session_id} 的 transcript，无法确认归属目录。\n"
            "编辑器内嵌 agent（非终端入口）的会话不在 CLI 的会话体系里，"
            "不能用 resume 续跑。"
        )
    if _norm(owner) != _norm(target_dir):
        raise DispatchError(
            f"session {session_id} 属于 {owner}，不能在 {_norm(target_dir)} 里续跑。\n"
            "换目录续跑会让它以为自己在原仓、实际改的是这里的文件。"
        )


# ------------------------------------------------------------------ 只读派发检查

UUID_PATTERN = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SESSION_PREFIX_PATTERN = r"[0-9a-f]{6,8}"
PERMISSION_CLASSES = {
    "default": "prompting", "acceptEdits": "prompting",
    "dontAsk": "prompting", "auto": "prompting",
    "bypassPermissions": "bypass",
}
DELIVERY_NOTICES = {
    "held by that session": "待审批",
    "not approved before expiry": "已过期",
    "approved and released to that session": "已批准投递",
    "refused by that session": "已拒绝",
}
BLOCKED_DELIVERIES = {"待审批", "已过期", "已拒绝"}
INBOX_RECEIPT = "已入箱（尚无已读回执）"


def preflight_transcript(session_id: str) -> Path:
    if not re.fullmatch(rf"(?:{SESSION_PREFIX_PATTERN}|{UUID_PATTERN})", session_id):
        raise DispatchError("会话 ID 应为完整 UUID 或 6–8 位前缀")
    matches = [
        path for path in Path(projects_root()).glob(f"*/{session_id}*.jsonl")
        if re.fullmatch(UUID_PATTERN, path.stem) and path.is_file()
    ]
    if len(matches) != 1:
        problem = "匹配到多个 transcript" if matches else "找不到 transcript"
        raise DispatchError(f"会话 {session_id} {problem}，无法核验")
    return matches[0]


def session_registrations():
    for path in (Path(claude_home()) / "sessions").glob("*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            yield record


def registered_session_id(name: str) -> str:
    matches = set()
    for record in session_registrations():
        session_id = record.get("sessionId")
        if record.get("name") == name and isinstance(session_id, str) and re.fullmatch(
            UUID_PATTERN, session_id
        ):
            matches.add(session_id)
    if len(matches) != 1:
        problem = "名称对应多个会话" if matches else "找不到登记名称"
        raise DispatchError(f"接收端{problem}，请用 --to 指定已核验的会话 ID")
    return matches.pop()


def registered_session_directories(session_ids: set[str]) -> dict[str, str]:
    latest = {}
    for record in session_registrations():
        session_id, cwd = record.get("sessionId"), record.get("cwd")
        if (
            isinstance(session_id, str) and session_id in session_ids
            and isinstance(cwd, str) and os.path.isabs(cwd)
        ):
            updated = record.get("updatedAt")
            if not isinstance(updated, (int, float)):
                updated = 0
            if session_id not in latest or updated > latest[session_id][0]:
                latest[session_id] = (updated, cwd)
    return {session_id: cwd for session_id, (_, cwd) in latest.items()}


def delivery_notice_status(record: dict, message_id: str) -> str | None:
    if record.get("type") != "queue-operation" or record.get("operation") != "enqueue":
        return None
    content = record.get("content")
    if not isinstance(content, str):
        return None
    header = re.match(
        r"\[Cross-session delivery notice\] Your message to another session was "
        r"([^()]+) \(recipient: [^\n]+?; msg_id: (" + UUID_PATTERN + r")\)\.",
        content,
    )
    if header and header[2] == message_id:
        return DELIVERY_NOTICES.get(header[1])
    return None


def read_preflight_transcript(path: Path, message_id: str | None = None, *, after=None) -> dict:
    mode = cwd = notice = denial = None
    in_inbox = received = False
    received_directories = set()
    boundary, expected_prefix = after if after is not None else (0, None)
    prefix = hashlib.sha256() if after is not None else None
    offset = 0
    prior_receipt = False
    try:
        with path.open("rb") as stream:
            for number, raw in enumerate(stream, start=1):
                if offset < boundary:
                    if offset + len(raw) > boundary or not raw.endswith(b"\n"):
                        raise DispatchError("消息回执边界不在完整记录之间")
                    prefix.update(raw)
                offset += len(raw)
                if after is not None and not raw.endswith(b"\n"):
                    continue
                line = raw.decode("utf-8", errors="replace")
                if (
                    '"permissionMode"' not in line and '"cwd"' not in line
                    and '"permissionDecision"' not in line
                    and (message_id is None or message_id not in line)
                ):
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue  # A running session can still be appending this record.
                if not isinstance(record, dict) or record.get("sessionId") != path.stem:
                    continue
                if record.get("isSidechain"):
                    continue
                record_mode = record.get("permissionMode")
                if isinstance(record_mode, str) and record.get("type") in ("permission-mode", "user"):
                    mode = record_mode
                directory = record.get("cwd")
                directory_observed = isinstance(directory, str) and os.path.isabs(directory)
                if directory_observed:
                    cwd = directory
                decision = record.get("permissionDecision")
                if isinstance(decision, dict) and decision.get("decision") == "reject":
                    reason = decision.get("reasonCode")
                    if not isinstance(reason, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_:-]{0,79}", reason):
                        reason = "来源未知"
                    stamp = record.get("timestamp")
                    if isinstance(stamp, str) and re.fullmatch(
                        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})", stamp
                    ):
                        denial = f"{reason}（{stamp}，JSONL 第 {number} 行）"
                    else:
                        denial = f"{reason}（JSONL 第 {number} 行）"
                if message_id is None or message_id not in line:
                    continue
                attachment = record.get("attachment")
                if (
                    record.get("type") == "attachment"
                    and isinstance(attachment, dict)
                    and attachment.get("type") == "queued_command"
                ):
                    # The receiver logs this attachment when the queued input reaches its turn.
                    origin = attachment.get("origin")
                    if (
                        isinstance(origin, dict)
                        and origin.get("kind") == "peer"
                        and origin.get("msg_id") == message_id
                    ):
                        if offset <= boundary:
                            prior_receipt = True
                        else:
                            received = True
                            if directory_observed:
                                received_directories.add(directory)
                result = record.get("toolUseResult")
                message = result.get("message") if isinstance(result, dict) else None
                if (
                    record.get("type") == "user"
                    and isinstance(message, str)
                    and result.get("msg_id") == message_id
                    and result.get("success") is True
                    and "in that session's inbox, not yet read by its Claude" in message
                ):
                    in_inbox = True
                notice = delivery_notice_status(record, message_id) or notice
    except OSError as exc:
        raise DispatchError(f"无法读取会话 {path.stem} 的 transcript") from exc

    if prefix is not None and (offset < boundary or prefix.hexdigest() != expected_prefix):
        raise DispatchError("消息回执边界与会话记录不符")
    if prior_receipt:
        received = False
        received_directories.clear()

    # Plan can belong to either class depending on the running client's capabilities.
    permission_class = PERMISSION_CLASSES.get(mode, "未知")
    mode_label = mode if permission_class != "未知" or mode == "plan" else "未知"
    delivery = notice or (INBOX_RECEIPT if in_inbox else "未知（无可识别回执）")
    return {"cwd": cwd, "mode": mode_label, "class": permission_class,
            "delivery": delivery, "denial": denial, "received": received,
            "received_directories": sorted(received_directories)}


def permission_classes_differ(first: str, second: str) -> bool:
    return first != second and "未知" not in (first, second)


def cmd_preflight(args) -> int:
    sender_id = args.sender or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sender_id:
        raise DispatchError("缺少发送端会话 ID，请传 --from")
    if args.message_id and not re.fullmatch(UUID_PATTERN, args.message_id):
        raise DispatchError("消息 ID 应为 SendMessage 返回的完整 UUID")
    sender = preflight_transcript(sender_id)
    sender_state = read_preflight_transcript(sender, args.message_id)
    delivery = sender_state["delivery"]
    try:
        target_id = args.target or registered_session_id(args.target_name)
        target = preflight_transcript(target_id)
        target_state = read_preflight_transcript(
            target, args.message_id if delivery == INBOX_RECEIPT else None
        )
        if target_state["received"]:
            delivery = "已投递（接收端日志确认）"
    finally:
        # Keep the sender receipt visible if the receiver transcript cannot be read.
        if args.message_id:
            print(f"消息回执 {args.message_id}  {delivery}")
            if delivery in BLOCKED_DELIVERIES:
                print("停止等待回复，保留回执，不自动重发")
    registered = registered_session_directories({sender.stem, target.stem})

    print("权限档及目录来自最近落盘的会话记录")
    for label, path, state in (
        ("发送端", sender, sender_state),
        ("接收端", target, target_state),
    ):
        print(f"{label} {path.stem}  {state['mode']} / {state['class']}")
        print(f"  cwd {state['cwd'] or '未知'}")
        if state["denial"]:
            print(f"  最近记录的工具拒绝 {state['denial']}")
        registered_dir = registered.get(path.stem)
        if registered_dir and _norm(registered_dir) != _norm(state["cwd"] or "/"):
            print(f"  登记目录 {registered_dir}")
    worktree = _norm(args.directory)
    if target_state["cwd"] is None:
        match = "接收端目录未知"
    elif _norm(target_state["cwd"]) != worktree:
        match = "与接收端 cwd 不匹配"
    else:
        match = "与接收端 cwd 匹配"
    print(f"目标 worktree {worktree or '/'}  {match}")
    sender_class, target_class = sender_state["class"], target_state["class"]
    if permission_classes_differ(sender_class, target_class):
        print("双方权限档不同，按 Claude Code 默认入站规则可能需要确认")
    return 0


def report_resume_preflight(session_id: str, directory: str, mode: str) -> None:
    """Report recorded and requested permission classes before launching a resume."""
    try:
        target = preflight_transcript(session_id)
        state = read_preflight_transcript(target)
    except DispatchError:
        print("续跑预检：旧会话权限档未知", file=sys.stderr)
        return

    cwd = state["cwd"]
    if cwd and _norm(cwd) != _norm(directory):
        print(f"续跑预检：最近记录的 cwd {cwd} 与目标 worktree {directory} 不匹配",
              file=sys.stderr)
    elif cwd is None:
        print("续跑预检：最近记录的 cwd 未知", file=sys.stderr)

    target_class = PERMISSION_CLASSES.get(mode, "未知")
    recorded_mode, recorded_class = state["mode"], state["class"]
    if permission_classes_differ(recorded_class, target_class):
        print(f"续跑预检：旧会话 {recorded_mode} / {recorded_class} 与本次 "
              f"{mode} / {target_class} 权限档不同", file=sys.stderr)
    elif "未知" in (recorded_class, target_class):
        print(f"续跑预检：旧会话 {recorded_mode} / {recorded_class}，"
              f"本次 {mode} / {target_class}", file=sys.stderr)

    sender_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sender_id:
        return
    try:
        sender = read_preflight_transcript(preflight_transcript(sender_id))
    except DispatchError:
        print("续跑预检：发送端权限档未知", file=sys.stderr)
        return
    if permission_classes_differ(sender["class"], target_class):
        print(f"续跑预检：发送端 {sender['mode']} / {sender['class']} 与本次 "
              f"{mode} / {target_class} 权限档不同，后续消息可能需要确认",
              file=sys.stderr)
    elif sender["class"] == "未知":
        print("续跑预检：发送端权限档未知", file=sys.stderr)


# ------------------------------------------------------------------ 参数校验

def validate_start_args(directory: str, name: str, prompt: str) -> None:
    if not directory:
        raise DispatchError("缺少目录参数")
    if not os.path.isdir(os.path.expanduser(directory)):
        raise DispatchError(f"目录不存在：{directory}")
    if not name:
        raise DispatchError("缺少会话名（用于跨会话寻址）")
    if any(c in name for c in "/ \t"):
        raise DispatchError(f"会话名不能含斜杠或空白：{name!r}")
    if not prompt.strip():
        raise DispatchError("缺少任务内容")


# ------------------------------------------------------------------ 环境与命令

def clean_env(env: dict) -> dict:
    return {k: v for k, v in env.items() if k not in STRIP_ENV}


def is_wrapper_path(path: str) -> bool:
    """识别常见的包装脚本名，避免把包装器当成真二进制。"""
    base = os.path.basename(path)
    return "wrapper" in base or base.endswith("-acp")


def resolve_binary() -> str:
    """优先用版本目录下的真二进制，绕开 PATH 上可能的包装脚本。"""
    versions_dir = os.path.join(os.path.expanduser("~"), ".local", "share",
                                "claude", "versions")
    if os.path.isdir(versions_dir):
        for v in sorted(os.listdir(versions_dir), reverse=True):
            p = os.path.join(versions_dir, v)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    import shutil
    found = shutil.which("claude")
    if found and not is_wrapper_path(found):
        return found
    raise DispatchError("找不到可用的 claude 二进制")


def build_start_argv(directory: str, name: str, prompt: str,
                     binary: str | None = None,
                     permission_mode: str | None = None,
                     disallowed_tools: list | tuple | None = None,
                     allow_dangerously_skip_permissions: bool = False,
                     allowed_tools: list | tuple | None = None,
                     settings_path: str | None = None) -> list:
    mode = permission_mode or DEFAULT_PERMISSION_MODE
    allowed = (
        [] if (allowed_tools is None or mode == "bypassPermissions")
        else _dedupe(_validate_tool_rules(allowed_tools, "allowed_tools"))
    )
    disallowed = _disallowed_tool_rules(disallowed_tools)
    argv = [binary or resolve_binary(), "--bg"]
    if settings_path:
        argv.extend(["--settings", settings_path])
    argv.extend(["--permission-mode", mode])
    if allow_dangerously_skip_permissions and mode != "bypassPermissions":
        argv.append("--allow-dangerously-skip-permissions")
    if allowed:
        argv.extend(["--allowedTools", *allowed])
    if disallowed:
        argv.extend(["--disallowedTools", *disallowed])
    argv.extend(["-n", name])
    if prompt.startswith("-"):
        argv.append("--")
    argv.append(prompt)
    return argv


def build_resume_argv(session_id: str, prompt: str,
                      binary: str | None = None,
                      permission_mode: str | None = None,
                      disallowed_tools: list | tuple | None = None,
                      allow_dangerously_skip_permissions: bool = False,
                      background: bool = False,
                      allowed_tools: list | tuple | None = None,
                      settings_path: str | None = None) -> list:
    mode = permission_mode or DEFAULT_PERMISSION_MODE
    allowed = (
        [] if (allowed_tools is None or mode == "bypassPermissions")
        else _dedupe(_validate_tool_rules(allowed_tools, "allowed_tools"))
    )
    disallowed = _disallowed_tool_rules(disallowed_tools)
    if background:
        argv = [binary or resolve_binary(), "--bg", "--resume", session_id]
    else:
        argv = [binary or resolve_binary(), "--resume", session_id, "-p"]
    if settings_path:
        argv.extend(["--settings", settings_path])
    argv.extend(["--permission-mode", mode])
    if allow_dangerously_skip_permissions and mode != "bypassPermissions":
        argv.append("--allow-dangerously-skip-permissions")
    if allowed:
        argv.extend(["--allowedTools", *allowed])
    if disallowed:
        argv.extend(["--disallowedTools", *disallowed])
    if allowed or disallowed or prompt.startswith("-"):
        argv.append("--")
    argv.append(prompt)
    return argv


def _agents_json() -> list:
    import shutil
    exe = shutil.which("claude")
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "agents", "--json"], text=True,
                             capture_output=True, timeout=15).stdout
        return json.loads(out)
    except (subprocess.SubprocessError, json.JSONDecodeError):
        return []


def is_session_running(session_id: str) -> bool:
    """运行中的后台会话不能被 resume；先给出可操作提示。"""
    short = session_id[:8]
    for r in _agents_json():
        if r.get("id") == short or r.get("sessionId") == session_id:
            return (r.get("state") or r.get("status")) in ("working", "busy")
    return False


# ------------------------------------------------------------------ 执行

def _run(argv: list, cwd: str, provider: dict) -> int:
    env = clean_env(dict(os.environ))
    env.update(provider.get("env") or {})
    env["ANTHROPIC_BASE_URL"] = provider["base_url"]
    env["ANTHROPIC_AUTH_TOKEN"] = provider["auth_token"]
    if provider.get("model"):
        env["ANTHROPIC_MODEL"] = provider["model"]
    env.pop("ANTHROPIC_API_KEY", None)
    try:
        proc = subprocess.run(argv, cwd=cwd, env=env, text=True,
                              capture_output=True)
    except FileNotFoundError:
        raise DispatchError(f"无法执行：{argv[0]}")
    secrets = [provider["auth_token"]]
    if proc.stdout.strip():
        print(redact(proc.stdout.strip(), secrets))
    if proc.returncode != 0:
        err = redact((proc.stderr or "").strip(), secrets)
        if err:
            print(err, file=sys.stderr)
    return proc.returncode


def _opt_str(args, primary: str, secondary: str, default: str | None = None) -> str | None:
    vals = vars(args)
    for key in (secondary, primary):
        val = vals.get(key)
        if isinstance(val, str):
            return val
    return default


def _opt_list(args, primary: str, secondary: str) -> list:
    vals = vars(args)
    out = []
    for key in (primary, secondary):
        val = vals.get(key)
        if isinstance(val, list):
            out.extend(val)
    return out


def _opt_bool(args, primary: str, secondary: str) -> bool:
    vals = vars(args)
    return vals.get(primary) is True or vals.get(secondary) is True


def _opt_tribool(args, primary: str, secondary: str) -> bool | None:
    vals = vars(args)
    for key in (secondary, primary):
        val = vals.get(key)
        if isinstance(val, bool):
            return val
    return None


def _resolve_cli_permissions(cfg: dict, args) -> dict:
    return resolve_permissions(
        cfg,
        cli_mode=_opt_str(args, "permission_mode", "sub_permission_mode"),
        cli_disallowed=_opt_list(args, "disallowed_tools", "sub_disallowed_tools") or None,
        cli_allow_skip=_opt_bool(
            args,
            "allow_dangerously_skip_permissions",
            "sub_allow_dangerously_skip_permissions",
        ),
        cli_workspace_write=_opt_tribool(args, "workspace_write", "sub_workspace_write"),
        cli_read_only=_opt_bool(args, "read_only", "sub_read_only"),
        cli_allowed=_opt_list(args, "allowed_tools", "sub_allowed_tools") or None,
    )


def _target_allowed_tools(perms: dict, directory: str) -> list:
    rules = []
    if perms["workspace_write"]:
        rules.extend(workspace_write_rules(directory))
    rules.extend(perms["allowed_tools"])
    return _dedupe(rules)


def cmd_start(args) -> int:
    validate_start_args(args.directory, args.name, args.prompt)
    cfg = load_config()
    provider_name = _opt_str(args, "provider", "sub_provider", default="default")
    provider = resolve_provider(cfg, provider_name)
    provider, probe_results = select_provider_model(
        provider, cli_model=_opt_str(args, "model", "sub_model")
    )
    summary = _format_probe_summary(provider.get("model", ""), probe_results)
    if summary:
        print(summary, file=sys.stderr)
    perms = _resolve_cli_permissions(cfg, args)
    settings_path = materialize_provider_settings(provider)
    argv = build_start_argv(
        args.directory,
        args.name,
        args.prompt,
        permission_mode=perms["permission_mode"],
        disallowed_tools=perms["disallowed_tools"],
        allow_dangerously_skip_permissions=perms["allow_dangerously_skip_permissions"],
        allowed_tools=_target_allowed_tools(perms, args.directory),
        settings_path=settings_path,
    )
    return _run(argv, os.path.expanduser(args.directory), provider)


def cmd_resume(args) -> int:
    session_id = args.session_id
    if not session_id:
        raise DispatchError("缺少 session id")
    if not args.prompt.strip():
        raise DispatchError("缺少任务内容")
    if not os.path.isdir(os.path.expanduser(args.directory)):
        raise DispatchError(f"目录不存在：{args.directory}")
    if re.fullmatch(SESSION_PREFIX_PATTERN, session_id):
        session_id = preflight_transcript(session_id).stem
    assert_resume_dir(session_id, args.directory)
    if is_session_running(session_id):
        raise DispatchError(
            f"session {session_id[:8]} 还在后台运行，不能直接 resume。\n"
            f"用 `claude attach {session_id[:8]}` 进入它的终端，或等会话退出后续跑。"
        )
    cfg = load_config()
    provider_name = _opt_str(args, "provider", "sub_provider", default="default")
    provider = resolve_provider(cfg, provider_name)
    perms = _resolve_cli_permissions(cfg, args)
    report_resume_preflight(session_id, args.directory, perms["permission_mode"])
    provider, probe_results = select_provider_model(
        provider, cli_model=_opt_str(args, "model", "sub_model")
    )
    summary = _format_probe_summary(provider.get("model", ""), probe_results)
    if summary:
        print(summary, file=sys.stderr)
    settings_path = materialize_provider_settings(provider)
    argv = build_resume_argv(
        session_id,
        args.prompt,
        permission_mode=perms["permission_mode"],
        disallowed_tools=perms["disallowed_tools"],
        allow_dangerously_skip_permissions=perms["allow_dangerously_skip_permissions"],
        background=vars(args).get("bg") is True,
        allowed_tools=_target_allowed_tools(perms, args.directory),
        settings_path=settings_path,
    )
    return _run(argv, os.path.expanduser(args.directory), provider)


def cmd_list(args) -> int:
    rows = _agents_json()
    bg = [r for r in rows if r.get("kind") == "background"]
    if not bg:
        print("没有后台会话。")
        return 0
    for r in bg:
        state = r.get("state") or r.get("status") or "?"
        print(f"{r.get('id'):9} {state:9} {r.get('name') or '-':24} {r.get('cwd')}")
    return 0


def cmd_check(args) -> int:
    """检查配置是否可用，不启动任何会话。加 --probe 可实测模型优先级队列。"""
    cfg = load_config()
    name = _opt_str(args, "provider", "sub_provider", default="default")
    provider = resolve_provider(cfg, name)
    cli_model = _opt_str(args, "model", "sub_model")
    probe_results = []
    if vars(args).get("probe") is True:
        provider, probe_results = select_provider_model(provider, cli_model=cli_model)
    elif cli_model:
        provider = dict(provider, model=cli_model.strip())
    perms = _resolve_cli_permissions(cfg, args)
    ws_label = "write（目标目录内 Write/Edit）" if perms["workspace_write"] else "read-only"
    if perms["permission_mode"] == "bypassPermissions":
        ws_label = "bypassPermissions（由 Claude 原生规则处理）"
    settings_label = None
    if provider.get("settings_file"):
        path = os.path.abspath(os.path.expanduser(provider["settings_file"]))
        if not os.path.isfile(path):
            raise DispatchError(f"provider settings_file 不存在：{path}")
        settings_label = path
    elif provider.get("override_settings") or provider.get("settings"):
        slug = _safe_provider_slug(name)
        if provider.get("model"):
            slug = f"{slug}--{_safe_provider_slug(provider['model'])}"
        settings_label = os.path.join(
            claude_home(), "dispatch", "generated",
            f"{slug}.settings.json（启动时生成覆盖）",
        )
    print(f"provider   : {name}")
    print(f"base_url   : {provider['base_url']}")
    if provider.get("allow_loopback"):
        print("loopback   : allowed（常驻本机桥接服务）")
    print(f"model      : {provider['model'] or '(继承默认)'}")
    if provider.get("model_priority"):
        chain = " -> ".join(provider["model_priority"])
        print(f"priority   : {chain}（单模型探测超时 {provider['model_probe_timeout_seconds']:g}s）")
    if probe_results:
        parts = [f"{m}:{'OK ' + d if ok else d}" for m, ok, d in probe_results]
        print(f"probe      : {' | '.join(parts)} => {provider['model']}")
    print(f"auth_token : {'已配置（%d 字符）' % len(provider['auth_token'])}")
    if settings_label:
        print(f"settings   : {settings_label}")
    print(f"permission : {perms['permission_mode']}")
    print(f"workspace  : {ws_label}")
    if perms["allowed_tools"]:
        print(f"allowed    : {len(perms['allowed_tools'])} 条 extra allowed_tools")
    print(f"native deny: {len(perms['disallowed_tools'])} 条显式透传的 Claude 规则")
    print(f"binary     : {resolve_binary()}")
    return 0


# ------------------------------------------------------------------ CLI

def _add_shared_options(parser, *, subcommand: bool = False) -> None:
    import argparse
    prefix = "sub_" if subcommand else ""
    sup = argparse.SUPPRESS if subcommand else None
    parser.add_argument(
        "--provider",
        dest=f"{prefix}provider",
        default=sup,
        help="使用配置里的哪个 provider（默认 default）",
    )
    parser.add_argument(
        "--model",
        dest=f"{prefix}model",
        default=sup,
        help="显式指定模型 ID（跳过 model_priority 启动探活）",
    )
    parser.add_argument(
        "--permission-mode",
        dest=f"{prefix}permission_mode",
        default=sup,
        choices=list(PERMISSION_MODES),
        help="后台会话的 Claude 权限模式（未配置时默认 dontAsk）",
    )
    ws_group = parser.add_mutually_exclusive_group()
    ws_group.add_argument(
        "--workspace-write",
        dest=f"{prefix}workspace_write",
        action="store_true",
        default=sup,
        help="在 dontAsk 下为目标工作目录放行路径限定的 Write/Edit（同属 prompting 档，无跨会话弹窗）",
    )
    ws_group.add_argument(
        "--no-workspace-write",
        dest=f"{prefix}workspace_write",
        action="store_false",
        default=sup,
        help="关闭目标工作目录的 Write/Edit 放行",
    )
    parser.add_argument(
        "--read-only",
        dest=f"{prefix}read_only",
        action="store_true",
        default=sup,
        help="纯只读派发（强制 dontAsk 且不放行目标目录 Write/Edit）",
    )
    parser.add_argument(
        "--allowed-tool",
        dest=f"{prefix}allowed_tools",
        action="append",
        default=sup,
        help="追加一条允许工具/命令规则（可重复传参，透传给 --allowedTools）",
    )
    parser.add_argument(
        "--disallowed-tool",
        dest=f"{prefix}disallowed_tools",
        action="append",
        default=sup,
        help="追加一条禁止工具/命令规则（可重复传参，透传给 --disallowedTools）",
    )
    parser.add_argument(
        "--allow-dangerously-skip-permissions",
        dest=f"{prefix}allow_dangerously_skip_permissions",
        action="store_true",
        default=sup,
        help="在非 bypass 模式下仍允许 attach 后通过 Shift+Tab 切入 bypassPermissions",
    )


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(
        prog="cc-dispatch",
        description="跨目录派发 Claude Code 后台会话")
    _add_shared_options(p, subcommand=False)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("start", help="新建后台会话并立刻开始")
    _add_shared_options(s, subcommand=True)
    s.add_argument("directory")
    s.add_argument("name")
    s.add_argument("prompt")
    s.set_defaults(func=cmd_start)

    r = sub.add_parser("resume", help="续跑已有会话（多轮）")
    _add_shared_options(r, subcommand=True)
    r.add_argument(
        "--bg",
        action="store_true",
        help="以常驻后台会话模式续跑（claude --bg --resume），而非 -p 单轮同步输出",
    )
    r.add_argument("session_id")
    r.add_argument("directory")
    r.add_argument("prompt")
    r.set_defaults(func=cmd_resume)

    ls = sub.add_parser("list", help="列出后台会话")
    ls.set_defaults(func=cmd_list)

    ck = sub.add_parser("check", help="检查配置是否可用")
    _add_shared_options(ck, subcommand=True)
    ck.add_argument(
        "--probe",
        action="store_true",
        help="按 model_priority 实测候选模型响应速度（发送极小探活请求）",
    )
    ck.set_defaults(func=cmd_check)

    pf = sub.add_parser("preflight", help="只读检查会话权限档、目标 worktree 和消息回执")
    pf.add_argument("directory", help="预期的目标 worktree 目录")
    pf.add_argument("--from", dest="sender", help="发送端会话 ID，默认取 Claude 当前会话")
    peer = pf.add_mutually_exclusive_group(required=True)
    peer.add_argument("--to", dest="target", help="接收端会话 UUID 或唯一前缀")
    peer.add_argument("--to-name", dest="target_name", help="接收端唯一的本机会话登记名称")
    pf.add_argument("--message-id", help="可选，按 SendMessage 的完整 msg_id 核对消息回执和投递")
    pf.set_defaults(func=cmd_preflight)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except DispatchError as exc:
        print(f"cc-dispatch: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
