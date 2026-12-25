#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四个已知缺陷的回归用例：全部在临时 HOME 与临时仓库副本里跑，不碰真机配置。

    python3 tools/environment/tests/regression.py

每个用例对应一条 2026-09-07 审查里被点名的问题：

    1  更新 Skill 会覆盖用户修改                       → 写入前先证明归属与摘要
    2  restore 丢失安装后新增的配置 / 首装撤不干净      → manifest v2 + 块级回滚
    3  重新引入重复 Skill，检查器却报告通过             → 按客户端可发现全集判重名
    4  缺工具、版本过低时只报告，不安装 / 不更新        → install_cmd / update_cmd

只用标准库，兼容 Python 3.9。任何一条不通过就以非 0 退出。
"""

from concurrent.futures import ThreadPoolExecutor
import contextlib
import html
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import warnings
from unittest import mock

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_DIR = os.path.dirname(HERE)

BASHRC_BEFORE = """# 沙盒 ~/.bashrc
export SANDBOX_MARK=1

case $- in
  *i*) ;;
    *) return;;
esac

alias ll='ls -l'
"""

SKILL_BODY = "沙盒用的 Skill 正文，只为验证写入与回滚。\n"
FRONTMATTER = ("---\nname: demo-skill\ndescription: 回归用例专用，不会被安装到真机。\n"
               "author: blackfaced\ndisable-model-invocation: true\n---\n")

FAILS = []
PASSES = []
_LOCAL = threading.local()


def _emit(line):
    rec = getattr(_LOCAL, "recorder", None)
    if rec is not None:
        rec["lines"].append(line)
    else:
        print(line)


def check(name, ok, detail=""):
    rec = getattr(_LOCAL, "recorder", None)
    line = "  %s %s%s" % ("✓" if ok else "✗", name, ("　— " + detail) if detail else "")
    if rec is not None:
        (rec["passes"] if ok else rec["fails"]).append(name)
        rec["lines"].append(line)
    else:
        (PASSES if ok else FAILS).append(name)
        print(line)


def isolated_env(home, extra=None):
    env = dict(os.environ)
    env["HOME"] = home
    env["CODEX_HOME"] = os.path.join(home, ".codex")
    env["TRAE_HOME"] = os.path.join(home, ".trae")
    env["XDG_CONFIG_HOME"] = os.path.join(home, ".config")
    env["XDG_DATA_HOME"] = os.path.join(home, ".local", "share")
    env["XDG_STATE_HOME"] = os.path.join(home, ".local", "state")
    env["GIT_CONFIG_GLOBAL"] = os.path.join(home, ".gitconfig")
    # macOS system Python may otherwise create stdlib bytecode in HOME,
    # which obscures whether the environment manager itself wrote anything.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


def write(path, text):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def read(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


class Sandbox(object):
    """一份可丢弃的仓库副本 + 一个可丢弃的 HOME。"""

    def __init__(self, root):
        self.root = root
        self.home = os.path.join(root, "home")
        self.repo = os.path.join(root, "repo")
        self.env_dir = os.path.join(self.repo, "tools", "environment")
        os.makedirs(os.path.join(self.env_dir, "profiles"))
        for name in ("env.py", "skills_discovery.py", "kimi_skills_discovery.py"):
            shutil.copy2(os.path.join(ENV_DIR, name), os.path.join(self.env_dir, name))
        skill_dir = os.path.join(self.repo, "skills", "demo-skill")
        os.makedirs(os.path.join(skill_dir, "clients"))
        write(os.path.join(skill_dir, "SKILL.md"), SKILL_BODY)
        write(os.path.join(skill_dir, "clients", "shared.frontmatter.md"), FRONTMATTER)
        for sub in (".agents/skills", ".claude/skills", ".trae/skills", "bin"):
            os.makedirs(os.path.join(self.home, sub))
        write(os.path.join(self.home, ".bashrc"), BASHRC_BEFORE)
        # 让 bash -lc 能看到沙盒 bin，工具用例才有地方装假二进制
        write(os.path.join(self.home, ".bash_profile"),
              'export PATH="$HOME/bin:$PATH"\n[ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc"\n')

    def profile(self, data):
        write(os.path.join(self.env_dir, "profiles", "harness.json"),
              json.dumps(data, ensure_ascii=False, indent=2))

    def run(self, *argv, env_extra=None):
        extra = {"PATH": os.path.join(self.home, "bin") + os.pathsep + os.environ.get("PATH", "")}
        if env_extra:
            extra.update(env_extra)
        env = isolated_env(self.home, extra)
        proc = subprocess.Popen(
            [sys.executable, "-B", os.path.join(self.env_dir, "env.py")] + list(argv),
            cwd=self.repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            universal_newlines=True)
        out, _ = proc.communicate(timeout=600)
        return proc.returncode, out

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def state(self):
        target = self.path(".ai-workbench", "environment", "state.json")
        return json.loads(read(target)) if os.path.isfile(target) else {"components": {}}

    def latest_backup(self):
        root = self.path(".ai-workbench", "environment", "backups")
        return sorted(os.listdir(root))[-1]


def base_profile(components, clients=None):
    return {
        "profile": "harness",
        "os": "Any",
        "shell": "/bin/bash",
        "why": "回归用例",
        "clients": clients or {"shared": {"skills_dir": "~/.agents/skills"}},
        "components": components,
    }


DEMO_SKILL = {
    "id": "demo-skill",
    "type": "skill",
    "name": "demo-skill",
    "body": "skills/demo-skill/SKILL.md",
    "source": "repo:skills/demo-skill",
    "revision": "in-repo",
    "clients": {
        "shared": {
            "dir": "~/.agents/skills",
            "frontmatter": "skills/demo-skill/clients/shared.frontmatter.md",
            "link_from": "~/.claude/skills",
        }
    },
}

DEMO_BLOCK = {
    "id": "demo-block",
    "type": "config_block",
    "path": "~/.bashrc",
    "comment_prefix": "#",
    "insert_before_re": "^case \\$- in",
    "why": "回归用例：验证块级回滚",
    "body": ["export DEMO_MANAGED=1"],
}


# --------------------------------------------------------------------------
# 用例 1：更新 Skill 不许覆盖用户修改
# --------------------------------------------------------------------------

def case_skill_overwrite(root):
    _emit("\n[用例 1] Skill 写入前的归属 / 摘要校验")
    box = Sandbox(os.path.join(root, "one"))
    box.profile(base_profile([DEMO_SKILL]))
    rc, _out = box.run("apply", "--profile", "harness")
    target = box.path(".agents", "skills", "demo-skill", "SKILL.md")
    check("首次 apply 成功且落盘", rc == 0 and os.path.isfile(target))
    check("符号链接建好", os.path.realpath(box.path(".claude", "skills", "demo-skill"))
          == os.path.realpath(box.path(".agents", "skills", "demo-skill")))

    mine = read(target) + "\n用户自己加的一行，不许被吃掉。\n"
    write(target, mine)
    rc, out = box.run("plan", "--profile", "harness")
    check("用户改过之后 plan 判为需人处理", "与安装记录不一致" in out)
    rc, out = box.run("apply", "--profile", "harness")
    check("apply 不覆盖用户修改", read(target) == mine)
    check("apply 以 rc=1 报出该冲突", rc == 1)

    # 目标存在但不是本入口装的
    box2 = Sandbox(os.path.join(root, "two"))
    box2.profile(base_profile([DEMO_SKILL]))
    foreign = box2.path(".agents", "skills", "demo-skill", "SKILL.md")
    os.makedirs(os.path.dirname(foreign))
    write(foreign, "别人的 Skill，跟本入口无关。\n")
    rc, out = box2.run("apply", "--profile", "harness")
    check("陌生同名文件不被接管", read(foreign) == "别人的 Skill，跟本入口无关。\n")
    check("并给出「不是本入口装的」结论", "不是本入口装的" in out)


# --------------------------------------------------------------------------
# 用例 2：restore 的三类操作与安装后改动保护
# --------------------------------------------------------------------------

def case_restore(root):
    _emit("\n[用例 2] restore：块级回滚 / 首装完整撤销 / 安装后改动保护")
    box = Sandbox(os.path.join(root, "one"))
    box.profile(base_profile([DEMO_BLOCK, DEMO_SKILL]))
    rc, _out = box.run("apply", "--profile", "harness")
    check("apply 成功", rc == 0)
    backup = box.latest_backup()

    # 安装之后用户又往同一个文件里加了自己的东西
    bashrc = box.path(".bashrc")
    write(bashrc, read(bashrc) + "\nexport USER_ADDED_AFTER_INSTALL=1\n")

    rc, out = box.run("restore", "--backup", backup, "--dry-run")
    check("dry-run 不动文件", "USER_ADDED_AFTER_INSTALL" in read(bashrc) and rc == 0)

    rc, out = box.run("restore", "--backup", backup)
    text = read(bashrc)
    check("受管块已撤掉", "DEMO_MANAGED" not in text)
    check("安装后新增的用户配置还在", "USER_ADDED_AFTER_INSTALL=1" in text)
    check("块外原有内容一字未动", "alias ll='ls -l'" in text and "SANDBOX_MARK=1" in text)
    check("插入块时带的空行也撤干净了", "\n\n\ncase $- in" not in text)
    check("首装的 Skill 文件被删除",
          not os.path.exists(box.path(".agents", "skills", "demo-skill", "SKILL.md")))
    check("本入口新建的 Skill 目录被删除",
          not os.path.exists(box.path(".agents", "skills", "demo-skill")))
    check("首装的符号链接被删除", not os.path.lexists(box.path(".claude", "skills", "demo-skill")))
    check("安装记录已清空", box.state().get("components") == {})
    rc, out = box.run("plan", "--profile", "harness")
    check("撤销后 plan 回到「待安装」而不是「被改过」",
          "待安装" in out and "不是本入口装的" not in out)

    # 安装后被改过的目标：默认跳过，--force 才回滚
    box2 = Sandbox(os.path.join(root, "two"))
    box2.profile(base_profile([DEMO_BLOCK]))
    box2.run("apply", "--profile", "harness")
    backup2 = box2.latest_backup()
    target = box2.path(".bashrc")
    write(target, read(target).replace("export DEMO_MANAGED=1", "export DEMO_MANAGED=0"))
    rc, out = box2.run("restore", "--backup", backup2)
    check("块被改过时默认跳过", "DEMO_MANAGED=0" in read(target) and "跳过" in out)
    rc, out = box2.run("restore", "--backup", backup2, "--force")
    check("--force 才真的回滚", "DEMO_MANAGED" not in read(target))


# --------------------------------------------------------------------------
# 用例 3：重复 Skill 必须被检查出来
# --------------------------------------------------------------------------

def case_duplicates(root):
    _emit("\n[用例 3] 按客户端可发现全集判重名")
    box = Sandbox(os.path.join(root, "one"))
    clients = {
        "shared": {"skills_dir": "~/.agents/skills"},
        "fakecli": {"skills_dir": "~/.trae/skills",
                    "discovery_dirs": ["~/.trae/skills", "~/.agents/skills"]},
    }
    box.profile(base_profile([DEMO_SKILL], clients))
    box.run("apply", "--profile", "harness")
    rc, out = box.run("check", "--profile", "harness")
    check("单副本时检查通过", rc == 0 and "重名 0 项" in out)

    # 人为在另一个客户端目录里再放一份（正是之前 Mac 上的形态）
    dup = box.path(".trae", "skills", "demo-skill")
    os.makedirs(dup)
    write(os.path.join(dup, "SKILL.md"), FRONTMATTER + "\n另一份副本。\n")
    rc, out = box.run("check", "--profile", "harness")
    check("聚合发现下重名被判出", "重名 ✗ demo-skill" in out)
    check("check 因此以 rc=1 收尾", rc == 1)

    # 同一目标的符号链接别名不算重复
    shutil.rmtree(dup)
    os.symlink(box.path(".agents", "skills", "demo-skill"), dup)
    rc, out = box.run("check", "--profile", "harness")
    check("符号链接别名不误判为重复", rc == 0 and "同一目标的别名" in out)

    # 原生发现接口失败时必须报错，不能静悄悄当通过
    clients["fakecli"] = {"skills_dir": "~/.trae/skills", "discovery_cmd": "exit 7"}
    box.profile(base_profile([DEMO_SKILL], clients))
    rc, out = box.run("check", "--profile", "harness")
    check("原生发现失败不被当作通过", rc == 1 and "无法确认可发现集合" in out)


# --------------------------------------------------------------------------
# 用例 4：缺工具要装，版本低要更新
# --------------------------------------------------------------------------

def tool_component(**extra):
    comp = {
        "id": "demotool",
        "type": "tool",
        "bin": "demotool",
        "owner": "harness",
        "required": True,
        "version_cmd": "demotool --version",
        "version_re": "demotool ([0-9]+\\.[0-9]+\\.[0-9]+)",
        "identity_re": "^demotool ",
    }
    comp.update(extra)
    return comp


def fake_tool_cmd(version):
    """一条把假二进制写进沙盒 bin 的命令，冒充某个软件的安装器。"""
    return ('mkdir -p "$HOME/bin" && printf \'#!/bin/sh\\necho "demotool %s"\\n\' '
            '> "$HOME/bin/demotool" && chmod +x "$HOME/bin/demotool"' % version)


def case_tools(root):
    _emit("\n[用例 4] 工具缺失要装、版本低要更新")
    box = Sandbox(os.path.join(root, "one"))
    box.profile(base_profile([tool_component(install_cmd=fake_tool_cmd("1.0.0"))]))
    rc, out = box.run("plan", "--profile", "harness")
    check("缺失且有渠道时进入待改动", "安装 demotool" in out)
    rc, out = box.run("apply", "--profile", "harness")
    check("apply 真的装上了", rc == 0 and os.path.isfile(box.path("bin", "demotool")))
    rc, out = box.run("check", "--profile", "harness")
    check("装完 check 通过", rc == 0)

    # 版本低于底线 → 更新
    box.profile(base_profile([tool_component(min_version="2.0.0",
                                             update_cmd=fake_tool_cmd("2.3.4"))]))
    rc, out = box.run("plan", "--profile", "harness")
    check("版本落后进入待改动而不是只报告", "更新 demotool" in out)
    rc, out = box.run("apply", "--profile", "harness")
    check("apply 后版本达标", rc == 0)
    rc, out = box.run("check", "--profile", "harness")
    check("更新后 check 通过", rc == 0)

    # 更新渠道无效（跑完版本还是低）→ 必须失败，不许假装成功
    box.profile(base_profile([tool_component(min_version="9.9.9",
                                             update_cmd=fake_tool_cmd("2.3.4"))]))
    rc, out = box.run("apply", "--profile", "harness")
    check("无效渠道被当场揭穿", rc == 1 and "这个渠道无效" in out)

    # 必需工具缺失且无渠道 → 需人处理
    box2 = Sandbox(os.path.join(root, "two"))
    box2.profile(base_profile([tool_component()]))
    rc, out = box2.run("check", "--profile", "harness")
    check("缺失且无渠道时判为需人处理", rc == 1 and "未登记已验证的安装渠道" in out)

    box5 = Sandbox(os.path.join(root, "five"))
    box5.profile(base_profile([tool_component(install_cmd="exit 17")]))
    rc, out = box5.run("apply", "--profile", "harness")
    check("安装器失败不能记为成功", rc == 1 and "install_cmd 失败（rc=17）" in out)

    box6 = Sandbox(os.path.join(root, "six"))
    box6.profile(base_profile([tool_component(install_cmd=fake_tool_cmd("1.0.0"),
                                              identity_re="^approved-tool ")]))
    rc, out = box6.run("apply", "--profile", "harness")
    check("安装后身份不符不能记为成功", rc == 1 and "身份断言失败" in out)

    # 由安装器组件负责的工具：本次计划包含它就不算漏，不包含就要如实报出
    installer = {"id": "fake-installer", "type": "installer", "owner": "harness",
                 "check_cmd": "test -x \"$HOME/bin/demotool\"",
                 "apply_cmd": fake_tool_cmd("3.0.0")}
    box3 = Sandbox(os.path.join(root, "three"))
    box3.profile(base_profile([installer, tool_component(install_via="fake-installer")]))
    rc, out = box3.run("plan", "--profile", "harness")
    check("有安装器兜底时不误判为无渠道", "由它负责装" in out)
    rc, out = box3.run("apply", "--profile", "harness")
    check("安装器把工具装上了", os.path.isfile(box3.path("bin", "demotool")))
    box4 = Sandbox(os.path.join(root, "four"))
    box4.profile(base_profile([installer, tool_component(install_via="fake-installer")]))
    rc, out = box4.run("plan", "--profile", "harness", "--only", "demotool")
    check("--only 把安装器挡在外面时如实报出", "没有包含该组件" in out)



# --------------------------------------------------------------------------
# 用例 5：历史副本清理不许丢东西，--force 是唯一的接管入口
# --------------------------------------------------------------------------

def skill_with_stale(stale, files=None):
    comp = json.loads(json.dumps(DEMO_SKILL))
    comp["stale_copies"] = stale
    if files:
        comp["clients"]["shared"]["files"] = files
    return comp


def case_stale_and_force(root):
    _emit("\n[用例 5] 历史副本清理与 --force 接管")

    # 5a 历史副本是指向受管副本的符号链接：删链接，绝不能顺着它删到真身
    box = Sandbox(os.path.join(root, "one"))
    box.profile(base_profile([skill_with_stale(["~/.trae/skills/demo-skill"])]))
    box.run("apply", "--profile", "harness")
    real = box.path(".agents", "skills", "demo-skill", "SKILL.md")
    link = box.path(".trae", "skills", "demo-skill")
    os.symlink(box.path(".agents", "skills", "demo-skill"), link)
    rc, out = box.run("plan", "--profile", "harness")
    check("符号链接形态的历史副本按链接处理", "是符号链接" in out)
    rc, out = box.run("apply", "--profile", "harness")
    check("链接被删掉", not os.path.lexists(link))
    check("链接指向的真身毫发无伤", os.path.isfile(real))

    # 5b 历史副本里有受管副本没有的文件：不许删，交给人
    box2 = Sandbox(os.path.join(root, "two"))
    box2.profile(base_profile([skill_with_stale(["~/.codex/skills/demo-skill"])]))
    box2.run("apply", "--profile", "harness")
    stale = box2.path(".codex", "skills", "demo-skill")
    os.makedirs(os.path.join(stale, "agents"))
    shutil.copy2(real.replace(box.home, box2.home), os.path.join(stale, "SKILL.md"))
    write(os.path.join(stale, "agents", "openai.yaml"), "policy:\n  allow_implicit_invocation: false\n")
    rc, out = box2.run("apply", "--profile", "harness")
    check("有对不上的文件时整条 block", rc == 1 and "删了会丢东西" in out)
    check("该文件确实没被删", os.path.isfile(os.path.join(stale, "agents", "openai.yaml")))

    # 5b-1 换个形态：历史副本正是本入口上一版自己写下的（旧 Profile 每客户端各一份）。
    # 内容与新版正文对不上，但安装记录能证明它是我的 —— 这种不该卡人。
    box5 = Sandbox(os.path.join(root, "five"))
    old_profile = json.loads(json.dumps(DEMO_SKILL))
    old_profile["clients"] = {"fakecli": {
        "dir": "~/.trae/skills",
        "frontmatter": "skills/demo-skill/clients/shared.frontmatter.md"}}
    box5.profile(base_profile([old_profile]))
    box5.run("apply", "--profile", "harness")
    legacy = box5.path(".trae", "skills", "demo-skill", "SKILL.md")
    check("旧 Profile 先把副本装进客户端目录", os.path.isfile(legacy))
    write(os.path.join(box5.repo, "skills", "demo-skill", "SKILL.md"), SKILL_BODY + "新版多了一行。\n")
    box5.profile(base_profile([skill_with_stale(["~/.trae/skills/demo-skill"])]))
    rc, out = box5.run("apply", "--profile", "harness")
    check("安装记录能证明归属时无需 --force", rc == 0 and not os.path.exists(os.path.dirname(legacy)))
    check("旧组件记录一并销号", "demo-skill:fakecli" not in json.dumps(box5.state()))

    # 5b-2 --force 是这里唯一的松绑方式，且仍然逐个文件备份
    rc, out = box2.run("plan", "--profile", "harness", "--force")
    check("--force 下历史副本进入待改动", "--force 删除历史副本" in out)

    # 5c 把这个附带文件纳入受管副本之后，历史副本就能安全删除
    write(os.path.join(box2.repo, "skills", "demo-skill", "clients", "openai.yaml"),
          "policy:\n  allow_implicit_invocation: false\n")
    box2.profile(base_profile([skill_with_stale(
        ["~/.codex/skills/demo-skill"],
        {"agents/openai.yaml": "skills/demo-skill/clients/openai.yaml"})]))
    rc, out = box2.run("apply", "--profile", "harness")
    managed_yaml = box2.path(".agents", "skills", "demo-skill", "agents", "openai.yaml")
    check("附带文件被装进受管副本", os.path.isfile(managed_yaml))
    check("历史副本随之删除", rc == 0 and not os.path.exists(stale))
    backup = box2.latest_backup()
    rc, out = box2.run("restore", "--backup", backup)
    check("restore 能把删掉的历史副本原样放回",
          os.path.isfile(os.path.join(stale, "agents", "openai.yaml")))
    check("同一次 restore 也撤掉了刚装的附带文件", not os.path.exists(managed_yaml))

    # 5d 陌生同名文件：默认不动，--force 才接管，且接管后能撤回
    box3 = Sandbox(os.path.join(root, "three"))
    box3.profile(base_profile([DEMO_SKILL]))
    foreign = box3.path(".agents", "skills", "demo-skill", "SKILL.md")
    os.makedirs(os.path.dirname(foreign))
    write(foreign, "装机之前就在这儿的东西。\n")
    rc, out = box3.run("apply", "--profile", "harness")
    check("默认仍然不接管", rc == 1 and read(foreign) == "装机之前就在这儿的东西。\n")
    rc, out = box3.run("apply", "--profile", "harness", "--force")
    check("--force 接管并留下审计说明", rc == 0 and "--force 接管" in out)
    check("接管后内容换成受管形态", "回归用例专用" in read(foreign))
    rc, out = box3.run("restore", "--backup", box3.latest_backup())
    check("接管前的原文件能一字不差地还原", read(foreign) == "装机之前就在这儿的东西。\n")



# --------------------------------------------------------------------------
# 用例 6：2026-09-07 第二轮审查复现的四条
# --------------------------------------------------------------------------

def case_symlink_adoption(root):
    _emit("\n[用例 6a] 接管符号链接：不许顺着它改写别人的文件")
    box = Sandbox(os.path.join(root, "one"))
    box.profile(base_profile([DEMO_SKILL]))
    victim = box.path("victim.md")
    write(victim, "别人的文件，一个字都不该被动。\n")
    target = box.path(".agents", "skills", "demo-skill", "SKILL.md")
    os.makedirs(os.path.dirname(target))
    os.symlink(victim, target)

    rc, out = box.run("apply", "--profile", "harness")
    check("默认不接管符号链接目标", rc == 1 and "是符号链接" in out)
    check("被指向的文件没被动", read(victim) == "别人的文件，一个字都不该被动。\n")

    rc, out = box.run("apply", "--profile", "harness", "--force")
    check("--force 后换掉的是链接本身", rc == 0 and not os.path.islink(target))
    check("受管内容落在原路径上", "回归用例专用" in read(target))
    check("链接指向的文件依然一字未改", read(victim) == "别人的文件，一个字都不该被动。\n")

    rc, out = box.run("restore", "--backup", box.latest_backup())
    check("restore 把符号链接接回去", os.path.islink(target) and os.readlink(target) == victim)
    check("原内容因此完好可达", read(target) == "别人的文件，一个字都不该被动。\n")


def case_update_rollback_keeps_record(root):
    _emit("\n[用例 6b] 更新的回滚要恢复上一版记录，而不是一律销号")
    box = Sandbox(os.path.join(root, "two"))
    box.profile(base_profile([DEMO_SKILL, DEMO_BLOCK]))
    box.run("apply", "--profile", "harness")
    first = box.latest_backup()

    # 第二版：Skill 正文与受管块同时改
    write(os.path.join(box.repo, "skills", "demo-skill", "SKILL.md"), SKILL_BODY + "第二版。\n")
    second_block = json.loads(json.dumps(DEMO_BLOCK))
    second_block["body"] = ["export DEMO_MANAGED=2"]
    box.profile(base_profile([DEMO_SKILL, second_block]))
    rc, out = box.run("apply", "--profile", "harness")
    check("第二版装得上", rc == 0)
    second = box.latest_backup()
    check("确实产生了新的备份", second != first)

    rc, out = box.run("restore", "--backup", second)
    check("回滚打印出「回到上一版」", "安装记录回到上一版" in out)
    skill = box.path(".agents", "skills", "demo-skill", "SKILL.md")
    check("Skill 正文回到第一版", "第二版" not in read(skill))
    check("受管块回到第一版", "export DEMO_MANAGED=1" in read(box.path(".bashrc")))

    # 关键：此时再更新到第二版，必须仍然认得出「这是我装的」
    rc, out = box.run("apply", "--profile", "harness")
    check("再次更新不再误判为「不是本入口装的」",
          rc == 0 and "不是本入口装的" not in out)
    check("第二版内容重新写上", "第二版" in read(skill))
    check("受管块也回到第二版", "export DEMO_MANAGED=2" in read(box.path(".bashrc")))


FAKE_SERVER = r'''#!/usr/bin/env python3
import json, signal, sys, time
# The fixture must respond to termination even if the invoking harness ignores it.
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
mode = sys.argv[1]
delay = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
for raw in sys.stdin:
    try:
        msg = json.loads(raw)
    except ValueError:
        continue
    if msg.get("id") != 2:
        continue
    time.sleep(delay)
    if mode == "silent":
        time.sleep(30)
        break
    group = {"cwd": "/tmp", "skills": [{"name": "demo-skill", "path": "/tmp/demo-skill/SKILL.md"}],
             "errors": [] if mode == "clean" else [{"path": "/tmp/broken/SKILL.md",
                                                    "message": "frontmatter 解析失败"}]}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"data": [group]}}) + "\n")
    sys.stdout.flush()
    break
'''


def fake_client(root, name, mode, delay=0.0):
    """造一个假的 app-server：<name> app-server 会被 skills_discovery.py 起起来。"""
    server = os.path.join(root, "fake_server.py")
    if not os.path.isfile(server):
        write(server, FAKE_SERVER)
    path = os.path.join(root, name)
    write(path, '#!/bin/sh\nexec python3 "%s" %s %s\n' % (server, mode, delay))
    os.chmod(path, 0o755)
    return path


def case_discovery_errors_and_timeout(root, parallel=False):
    _emit("\n[用例 6c] 原生发现：清单里的解析错误要传出来，超时要真的超时")
    os.makedirs(root, exist_ok=True)
    discovery = os.path.join(ENV_DIR, "skills_discovery.py")
    home = os.path.join(root, "home")
    os.makedirs(home, exist_ok=True)
    env = isolated_env(home, {"PATH": "%s:%s" % (root, os.environ["PATH"])})
    env_fast = dict(env, AIWB_DISCOVERY_TIMEOUT="0.5")

    fake_client(root, "cleancli", "clean")
    fake_client(root, "brokencli", "broken")
    fake_client(root, "slowcli", "clean", delay=3.0)
    fake_client(root, "silentcli", "silent")

    def run_one(cli_name, run_env):
        started = time.time()
        proc = subprocess.run([sys.executable, "-B", discovery, cli_name], env=run_env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return proc, time.time() - started

    calls = [("cleancli", env), ("brokencli", env), ("slowcli", env_fast), ("silentcli", env_fast)]
    if parallel:
        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            results = list(pool.map(lambda item: run_one(*item), calls))
    else:
        results = [run_one(*item) for item in calls]

    (proc_clean, _), (proc_broken, _), (proc_slow, elapsed_slow), (proc_silent, elapsed_silent) = results
    check("干净响应正常输出清单",
          proc_clean.returncode == 0 and b"demo-skill\t" in proc_clean.stdout)
    check("响应成功但带解析错误时判失败", proc_broken.returncode == 6)
    check("并把错误原文报出来", "frontmatter 解析失败" in proc_broken.stderr.decode("utf-8", "replace"))
    check("不吐出半张清单冒充结果", proc_broken.stdout == b"")
    check("0.5s 超时真的在 0.5s 附近返回（实测 %.1fs）" % elapsed_slow,
          proc_slow.returncode == 4 and elapsed_slow < 2.0)
    check("一直不出声也不会挂死（实测 %.1fs）" % elapsed_silent,
          proc_silent.returncode == 4 and elapsed_silent < 2.0)

    leftover = subprocess.run(["pgrep", "-f", os.path.join(root, "fake_server.py")],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    clean = leftover.returncode == 1 and leftover.stdout.strip() == b""
    check("子进程被收干净，没留下孤儿",
          clean,
          "" if clean else "rc=%d stderr=%s" % (
              leftover.returncode,
              leftover.stderr.decode("utf-8", "replace").strip(),
          ))

    import signal
    sd_copy = os.path.join(root, "skills_discovery_under_test.py")
    shutil.copy2(discovery, sd_copy)
    spec = importlib.util.spec_from_file_location("skills_discovery_under_test", sd_copy)
    sd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sd)

    # Fast-exiting child: reap() must use wait(timeout=...) without 50ms sleep polling.
    fast_durations = []
    wait_timeouts = []
    for _ in range(3):
        child = subprocess.Popen(
            [sys.executable, "-B", "-c",
             "import sys; sys.stdout.write('ok\\n'); sys.stdout.flush(); sys.stdin.read()"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        assert child.stdout.readline() == b"ok\n"
        orig_wait = child.wait
        def spy_wait(timeout=None, _orig=orig_wait):
            wait_timeouts.append(timeout)
            return _orig(timeout=timeout)
        child.wait = spy_wait
        t0 = time.monotonic()
        sd.reap(child)
        fast_durations.append(time.monotonic() - t0)
        assert child.poll() is not None
    fast_durations.sort()
    fast_median_ms = fast_durations[1] * 1000.0
    check("reap() 快速退出子进程走 wait(timeout=...) 且无 50ms 轮询等待（中位 %.1fms）" % fast_median_ms,
          fast_median_ms < 40.0 and any(t is not None for t in wait_timeouts),
          "samples_ms=%s wait_timeouts=%s" % ([round(d * 1000.0, 2) for d in fast_durations], wait_timeouts))

    # Stubborn child ignoring SIGTERM: reap() must escalate to SIGKILL and leave zero orphans.
    stubborn = subprocess.Popen(
        [sys.executable, "-B", "-c",
         "import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
         "sys.stdout.write('ready\\n'); sys.stdout.flush(); time.sleep(30)"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    assert stubborn.stdout.readline() == b"ready\n"
    stubborn_pid = stubborn.pid
    t0 = time.monotonic()
    sd.reap(stubborn, timeout=0.1)
    stubborn_elapsed = time.monotonic() - t0
    alive = True
    try:
        os.kill(stubborn_pid, 0)
    except ProcessLookupError:
        alive = False
    check("reap() 对忽略 SIGTERM 的子进程升级 SIGKILL 并收干净无孤儿（%.2fs, rc=%s）"
          % (stubborn_elapsed, stubborn.returncode),
          not alive and stubborn.poll() is not None and stubborn.returncode == -signal.SIGKILL and stubborn_elapsed < 1.5)


def case_profile_selection(root):
    print("\n[用例 7] 家用与工作 Mac：无法判定时不默认写工作机配置")
    os.makedirs(root)
    for name, system, hosts in [
        ("work-mac", "Darwin", {}),
        ("home-mac", "Darwin", {}),
        ("work-linux", "Linux", {"dev": {"match_hostname": "dev-test"}}),
    ]:
        write(os.path.join(root, name + ".json"), json.dumps({
            "os": system, "shell": "/bin/sh", "hosts": hosts, "components": []
        }))
    module_path = os.path.join(root, "env.py")
    shutil.copy2(os.path.join(ENV_DIR, "env.py"), module_path)
    spec = importlib.util.spec_from_file_location("profile_test_env", module_path)
    env = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(env)
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        check("备份目录 UTC 格式在新 Python 上无弃用警告",
              bool(re.fullmatch(r"\d{8}T\d{6}Z", env.utc_stamp())))
        check("状态时间 UTC 格式保持兼容",
              bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", env.utc_iso())))
        check("Unix epoch 0 不被误当成当前时间", env.utc_iso(0) == "1970-01-01T00:00:00Z")

    def run(system, host, *args):
        output = io.StringIO()
        with mock.patch.object(env, "PROFILE_DIR", root), \
             mock.patch.object(env, "STATE_PATH", os.path.join(root, "state.json")), \
             mock.patch.object(env.platform, "system", return_value=system), \
             mock.patch.object(env.socket, "gethostname", return_value=host), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                code = env.main(["plan"] + list(args))
            except SystemExit as exc:
                code = exc.code
        return code, output.getvalue()

    code, out = run("Darwin", "home-test")
    check("多个 Mac Profile 要求显式选择", code != 0 and "显式 --profile" in out)
    code, out = run("Darwin", "home-test", "--profile", "home-mac")
    check("显式 home-mac 使用家用配置", code == 0 and "profile=home-mac" in out)
    code, out = run("Linux", "dev-test.local")
    check("已登记 Linux 主机仍自动匹配", code == 0 and "profile=work-linux" in out)
    code, out = run("Linux", "unknown-host")
    check("未知 Linux 主机不猜配置", code != 0 and "显式 --profile" in out)
    code, out = run("Darwin", "dev-test")
    check("跨操作系统的主机名不选错 Profile", code != 0 and "显式 --profile" in out)
    os.unlink(os.path.join(root, "home-mac.json"))
    code, out = run("Darwin", "one-mac")
    check("只有一个 Mac Profile 时兼容自动选择", code == 0 and "profile=work-mac" in out)


def _snapshot_home(home):
    result = {}
    for folder, dirs, files in os.walk(home):
        for name in dirs + files:
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, home)
            if os.path.islink(path):
                result[rel] = ("link", os.readlink(path))
            elif os.path.isfile(path):
                with open(path, "rb") as handle:
                    result[rel] = ("file", handle.read())
            else:
                result[rel] = ("dir",)
    return result


def _implement_batch_components(profile_name):
    skill_names = ("deliver-spec", "test-design", "self-test-report", "writing-docs")
    profile = json.loads(read(os.path.join(ENV_DIR, "profiles", profile_name + ".json")))
    components = [c for c in profile["components"] if c["id"] in skill_names]
    expected_ids = (set(skill_names) if profile_name == "home-mac"
                    else set(skill_names) - {"deliver-spec"})
    ok = ("implement-batch" not in json.dumps(profile)
          and {c["id"] for c in components} == expected_ids)
    # work-* 已把 deliver-spec 交回 Dev Tracker 的按项目激活；本用例仍要验证
    # deliver-spec 的共装闭包，故从 home-mac 取同一组件构造 harness Profile。
    if profile_name != "home-mac":
        home_components = json.loads(
            read(os.path.join(ENV_DIR, "profiles", "home-mac.json")))["components"]
        missing = [c for c in home_components
                   if c["id"] == "deliver-spec" and c["id"] not in {x["id"] for x in components}]
        components = components + missing
    return skill_names, components, ok


def _case_implement_batch_docs():
    _emit("\n[用例 8] implement-batch 退役，deliver-spec 安装及旧文件恢复边界")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    retired = read(os.path.join(repo, "skills", "implement-batch", "SKILL.md"))
    check("旧正文只保留文档链接，不自动执行或委托",
          "Retired entry" in retired and "Do not start or automatically delegate" in retired
          and "preserve the existing spec, authorization, confirmed plan" in retired)
    acceptance = read(os.path.join(repo, "skills", "deliver-spec", "references", "spec-acceptance.md"))
    check("验收责任主语清晰且不再自我重复",
          "The parent agent using deliver-spec retains expected outcomes" in acceptance
          and "including its deliver-spec" not in acceptance)
    record = next(s for s in json.loads(read(os.path.join(repo, "skills", "sources.lock.json")))["skills"]
                  if s["name"] == "implement-batch")
    check("来源登记不再列旧入口安装渠道", record["verified"] is False
          and not record["clients"] and "install_paths" not in record)


def _case_implement_batch_profile_canonical(root, profile_name):
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    skill_names, components, profile_ok = _implement_batch_components(profile_name)
    check(profile_name + " 不登记旧名或隐式重装引用", profile_ok)
    box = Sandbox(os.path.join(root, profile_name, "canonical"))
    upstream = box.path(".agents", "skills", "implement-spec", "SKILL.md")
    os.makedirs(os.path.dirname(upstream))
    upstream_body = "---\nname: implement-spec\ndescription: Independent upstream fixture.\n---\nKeep unchanged.\n"
    write(upstream, upstream_body)
    writing_upstream = box.path(".agents", "skills", "writing-for-agents", "SKILL.md")
    os.makedirs(os.path.dirname(writing_upstream))
    writing_upstream_body = "---\nname: writing-for-agents\ndescription: Isolated upstream fixture.\n---\n"
    write(writing_upstream, writing_upstream_body)
    for name in skill_names:
        shutil.copytree(os.path.join(repo, "skills", name), os.path.join(box.repo, "skills", name))
    box.profile(base_profile(components))
    for verb in ("plan", "apply", "check"):
        for selectors in (("--only", "implement-batch"),
                          ("--only", "deliver-spec", "--only", "implement-batch")):
            before = _snapshot_home(box.home)
            rc, out = box.run(verb, "--profile", "harness", *selectors)
            check(profile_name + " " + verb + " " + "/".join(selectors) + " 旧名写入前失败",
                  rc != 0 and "未知 id" in out and "implement-batch" in out
                  and _snapshot_home(box.home) == before)
    # Exercise the shell entry too; argument parsing must not bypass rejection.
    shutil.copy2(os.path.join(ENV_DIR, "bootstrap.sh"), os.path.join(box.env_dir, "bootstrap.sh"))
    for flag in ([], ["--apply"], ["--check"]):
        before = _snapshot_home(box.home)
        proc = subprocess.run(["sh", os.path.join(box.env_dir, "bootstrap.sh"),
                               "--profile", "harness", "--only", "implement-batch"] + flag,
                              cwd=box.repo, env=isolated_env(box.home),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        check(profile_name + " bootstrap " + str(flag) + " 旧名失败且零写入",
              proc.returncode != 0 and "未知 id" in proc.stdout and _snapshot_home(box.home) == before)
    rc, out = box.run("plan", "--profile", "harness", "--only", "deliver-spec")
    check(profile_name + " 新入口 plan 只读且列出规范组件",
          rc == 0 and "deliver-spec" in out
          and not os.path.exists(box.path(".agents", "skills", "deliver-spec")))
    rc, out = box.run("apply", "--profile", "harness", "--only", "deliver-spec")
    check(profile_name + " 新入口安装成功", rc == 0, out if rc else "")
    installed = box.path(".agents", "skills", "deliver-spec")
    canonical = os.path.join(installed, "SKILL.md")
    source = os.path.join(repo, "skills", "deliver-spec")
    expected = read(os.path.join(source, "SKILL.md"))
    check(profile_name + " 规范正文完整匹配", os.path.isfile(canonical) and read(canonical) == expected)
    for companion in ("test-design", "self-test-report", "writing-docs"):
        check(profile_name + " 定向安装包含 " + companion,
              os.path.isfile(box.path(".agents", "skills", companion, "SKILL.md")))
    report_dir = box.path(".agents", "skills", "self-test-report")
    links = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", read(os.path.join(report_dir, "SKILL.md")))
    check(profile_name + " 报告可到达通用写作正文",
          "../writing-docs/SKILL.md" in links
          and os.path.isfile(os.path.join(report_dir, "../writing-docs/SKILL.md")))
    check(profile_name + " 写作来源随正文分发",
          os.path.isfile(box.path(".agents", "skills", "writing-docs", "references", "sources.md")))
    for resource in ("botmux.md", "spec-acceptance.md", "run-record.md", "staged-review.md",
                     "threads.md", "thread-harnesses.md", "codex-desktop-coordination.md"):
        target = os.path.join(installed, "references", resource)
        check(profile_name + " 保留完整资源 " + resource,
              os.path.isfile(target) and read(target) == read(os.path.join(source, "references", resource)))
    for document in (canonical, os.path.join(installed, "references", "spec-acceptance.md"),
                     os.path.join(installed, "references", "threads.md"),
                     os.path.join(installed, "references", "thread-harnesses.md"),
                     os.path.join(installed, "references", "codex-desktop-coordination.md")):
        links = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", read(document))
        targets = [os.path.normpath(os.path.join(os.path.dirname(document), link))
                   for link in links if not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", link)]
        check(profile_name + " " + os.path.basename(document) + " 安装引用均可打开",
              bool(targets) and all(os.path.isfile(target) for target in targets))
    rc, out = box.run("check", "--profile", "harness", "--only", "deliver-spec")
    check(profile_name + " 安装校验通过", rc == 0, out if rc else "")
    backup = box.latest_backup()
    before = _snapshot_home(box.home)
    rc, out = box.run("apply", "--profile", "harness")
    check(profile_name + " 默认共装幂等且不重装旧名", rc == 0 and _snapshot_home(box.home) == before
          and not os.path.lexists(box.path(".agents", "skills", "implement-batch")))
    rc, out = box.run("restore", "--backup", backup)
    check(profile_name + " 新入口首装共装恢复",
          rc == 0 and all(not os.path.exists(box.path(".agents", "skills", name, "SKILL.md"))
                          for name in skill_names) and not box.state()["components"])
    check(profile_name + " 写作上游未被接管或删除", read(writing_upstream) == writing_upstream_body)
    rc, out = box.run("apply", "--profile", "harness")
    check(profile_name + " 默认首次共装不安装旧名", rc == 0
          and not os.path.lexists(box.path(".agents", "skills", "implement-batch")))
    method = box.path(".agents", "skills", "test-design", "SKILL.md")
    os.unlink(method)
    rc, out = box.run("check", "--profile", "harness", "--only", "deliver-spec")
    check(profile_name + " 设计方法缺失可定位", rc == 1 and "test-design" in out)
    rc, out = box.run("apply", "--profile", "harness", "--only", "deliver-spec")
    check(profile_name + " 缺失方法可经新入口修复", rc == 0 and os.path.isfile(method))
    template = box.path(".agents", "skills", "test-design", "assets", "design-template.md")
    edited = read(template) + "\n用户修改的设计模板。\n"
    write(template, edited)
    rc, _out = box.run("check", "--profile", "harness", "--only", "deliver-spec")
    check(profile_name + " 共装设计模板漂移被检测", rc == 1)
    rc, _out = box.run("apply", "--profile", "harness", "--only", "deliver-spec")
    check(profile_name + " 共装设计模板修改受保护", rc == 1 and read(template) == edited)
    check(profile_name + " 独立上游 implement-spec 不受安装恢复影响", read(upstream) == upstream_body)


def _case_implement_batch_profile_legacy(root, profile_name):
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    skill_names, components, _profile_ok = _implement_batch_components(profile_name)
    writing_upstream_body = "---\nname: writing-for-agents\ndescription: Isolated upstream fixture.\n---\n"
    # Frozen pre-retirement managed shape: current profiles must never select it.
    box = Sandbox(os.path.join(root, profile_name, "legacy-state"))
    writing_upstream = box.path(".agents", "skills", "writing-for-agents", "SKILL.md")
    os.makedirs(os.path.dirname(writing_upstream))
    write(writing_upstream, writing_upstream_body)
    for name in skill_names:
        shutil.copytree(os.path.join(repo, "skills", name), os.path.join(box.repo, "skills", name))
    legacy = dict(DEMO_SKILL, id="implement-batch", name="implement-batch",
                  body="skills/legacy-body.md", source="repo:skills/implement-batch")
    legacy["clients"] = {"shared": {"dir": "~/.agents/skills",
                                     "frontmatter": "skills/legacy-frontmatter.md",
                                     "files": {"references/botmux.md": "skills/legacy-resource.md"}}}
    write(os.path.join(box.repo, "skills/legacy-resource.md"), "Frozen historical appendix.\n")
    write(os.path.join(box.repo, legacy["body"]), "Frozen legacy body.\n")
    write(os.path.join(box.repo, "skills/legacy-frontmatter.md"),
          "---\nname: implement-batch\ndescription: Frozen historical fixture.\n---\n")
    box.profile(base_profile([legacy]))
    rc, _out = box.run("apply", "--profile", "harness")
    old_entry = box.path(".agents", "skills", "implement-batch", "SKILL.md")
    old_backup = box.latest_backup()
    old_state = box.state()["components"].copy()
    old_rendered = read(old_entry)
    check(profile_name + " 历史 fixture 经真实 CLI 建立受管状态", rc == 0)
    mine = old_rendered + "\n用户修改，退役不能覆盖。\n"
    write(old_entry, mine)
    appendix = box.path(".agents", "skills", "implement-batch", "references", "botmux.md")
    old_appendix = read(appendix)
    mine_appendix = old_appendix + "\n用户附录修改。\n"
    write(appendix, mine_appendix)
    box.profile(base_profile(components))
    before = _snapshot_home(box.home)
    rc, out = box.run("apply", "--profile", "harness", "--only", "implement-batch")
    check(profile_name + " 有旧受管记录也不能重新选择旧名",
          rc != 0 and "未知 id" in out and _snapshot_home(box.home) == before)
    rc, out = box.run("apply", "--profile", "harness", "--only", "deliver-spec")
    new_backup = box.latest_backup()
    check(profile_name + " 新入口保留旧文件编辑和归属记录", rc == 0 and read(old_entry) == mine
          and read(appendix) == mine_appendix
          and all(box.state()["components"].get(key) == value for key, value in old_state.items()))
    rc, _out = box.run("restore", "--backup", new_backup)
    check(profile_name + " 恢复新入口不误删旧文件或记录", rc == 0 and read(old_entry) == mine
          and read(appendix) == mine_appendix and box.state()["components"] == old_state)
    rc, out = box.run("restore", "--backup", old_backup)
    check(profile_name + " 历史备份恢复保护安装后用户修改", rc == 0 and "跳过" in out
          and read(old_entry) == mine and read(appendix) == mine_appendix
          and box.state()["components"] == old_state)
    write(old_entry, old_rendered)
    write(appendix, old_appendix)
    rc, _out = box.run("restore", "--backup", old_backup)
    check(profile_name + " 历史首装备份仍可按原归属撤销", rc == 0
          and not os.path.exists(old_entry) and not box.state()["components"])
    rc, _out = box.run("apply", "--profile", "harness")
    check(profile_name + " 旧备份撤销后默认安装仍不复活旧名", rc == 0
          and not os.path.exists(old_entry))


def case_implement_batch_distribution(root):
    _case_implement_batch_docs()
    for profile_name in ("work-mac", "work-linux", "home-mac"):
        _case_implement_batch_profile_canonical(root, profile_name)
        _case_implement_batch_profile_legacy(root, profile_name)


def case_skill_install_with(root):
    _emit("\n[用例 13] install_with 只扩展显式共装项，错误在写入前可见")
    for suffix, install_with in (("unknown", ["absent"]), ("cycle", ["demo-skill"])):
        box = Sandbox(os.path.join(root, suffix))
        comp = dict(DEMO_SKILL, install_with=install_with)
        box.profile(base_profile([comp]))
        rc, out = box.run("apply", "--profile", "harness", "--only", "demo-skill")
        check(suffix + " 不返回部分安装成功",
              rc != 0 and "install_with" in out
              and not os.path.exists(box.path(".agents", "skills", "demo-skill")))
    box = Sandbox(os.path.join(root, "depends-on"))
    box.profile(base_profile([dict(DEMO_SKILL, depends_on=["not-installed"])]))
    rc, out = box.run("apply", "--profile", "harness", "--only", "demo-skill")
    check("depends_on 保留缺依赖跳过的旧语义",
          rc == 0 and "依赖缺失" in out
          and not os.path.exists(box.path(".agents", "skills", "demo-skill")))


def _case_self_test_report_profile(root, profile_name):
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    profile = json.loads(read(os.path.join(ENV_DIR, "profiles", profile_name + ".json")))
    skill_names = ("self-test-report", "deliver-spec", "test-design", "writing-docs")
    components = [c for c in profile["components"] if c["id"] in skill_names]
    expected_ids = (set(skill_names) if profile_name == "home-mac"
                    else set(skill_names) - {"deliver-spec"})
    check(profile_name + " 登记报告、设计、写作与规范交付组件",
          {c["id"] for c in components} == expected_ids)
    if profile_name != "home-mac":
        # work-* 已把 deliver-spec 交回 Dev Tracker 项目激活；本用例仍验证
        # deliver-spec 的报告引用，故从 home-mac 取同一组件补齐 harness。
        home_components = json.loads(
            read(os.path.join(ENV_DIR, "profiles", "home-mac.json")))["components"]
        components = components + [c for c in home_components
                                   if c["id"] == "deliver-spec"
                                   and c["id"] not in {x["id"] for x in components}]
    if len(components) != len(skill_names):
        return
    box = Sandbox(os.path.join(root, profile_name))
    upstream = box.path(".agents", "skills", "writing-for-agents", "SKILL.md")
    os.makedirs(os.path.dirname(upstream))
    write(upstream, "---\nname: writing-for-agents\ndescription: Isolated upstream fixture.\n---\n")
    for name in skill_names:
        shutil.copytree(os.path.join(repo, "skills", name), os.path.join(box.repo, "skills", name))
    box.profile(base_profile(components))
    rc, out = box.run("apply", "--profile", "harness", "--only", "self-test-report")
    check(profile_name + " 报告 Skill 可独立安装", rc == 0, out if rc else "")
    check(profile_name + " 独立安装报告同时提供通用写作能力",
          os.path.isfile(box.path(".agents", "skills", "writing-docs", "SKILL.md")))
    installed = box.path(".agents", "skills", "self-test-report")
    source = os.path.join(repo, "skills", "self-test-report")
    expected = read(os.path.join(source, "SKILL.md"))
    check(profile_name + " 正文只有一个 frontmatter 且完整匹配",
          os.path.isfile(os.path.join(installed, "SKILL.md"))
          and read(os.path.join(installed, "SKILL.md")) == expected)
    for rel, src in (("assets/report-template.md", "assets/report-template.md"),
                     ("agents/openai.yaml", "clients/openai.yaml")):
        target = os.path.join(installed, rel)
        check(profile_name + " 完整分发 " + rel,
              os.path.isfile(target) and read(target) == read(os.path.join(source, src)))
    rc, out = box.run("apply", "--profile", "harness", "--only", "deliver-spec")
    check(profile_name + " 安装规范验收引用", rc == 0, out if rc else "")
    acceptance = box.path(".agents", "skills", "deliver-spec", "references", "spec-acceptance.md")
    links = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", read(acceptance))
    report_links = [link for link in links if "self-test-report/" in link]
    check(profile_name + " 安装后的正文和模板引用可解析",
          len(report_links) == 2 and all(os.path.isfile(os.path.join(os.path.dirname(acceptance), link))
                                         for link in report_links))
    rc, out = box.run("check", "--profile", "harness")
    check(profile_name + " 报告与批次 Skill 检查通过", rc == 0, out if rc else "")
    before = box.state()
    rc, out = box.run("apply", "--profile", "harness")
    check(profile_name + " 重复安装幂等", rc == 0 and box.state() == before, out if rc else "")
    template = os.path.join(installed, "assets", "report-template.md")
    edited = read(template) + "\n用户自定义，不能覆盖。\n"
    write(template, edited)
    rc, _out = box.run("apply", "--profile", "harness", "--only", "self-test-report")
    check(profile_name + " 用户模板修改受保护", rc == 1 and read(template) == edited)
    rc, _out = box.run("check", "--profile", "harness", "--only", "self-test-report")
    check(profile_name + " 模板漂移不能被判通过", rc == 1)


def case_self_test_report_distribution(root):
    _emit("\n[用例 9] self-test-report 独立安装与 deliver-spec 报告引用")
    for profile_name in ("work-mac", "work-linux", "home-mac"):
        _case_self_test_report_profile(root, profile_name)


def case_self_test_report_v2_contract():
    print("\n[用例 14] self-test-report V2 只归一化结果、审查证据和形成准入摘要")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    report = read(os.path.join(repo, "skills", "self-test-report", "SKILL.md"))
    template = read(os.path.join(repo, "skills", "self-test-report", "assets", "report-template.md"))
    frontmatter = report.split("---", 2)[1]
    openai = read(os.path.join(repo, "skills", "self-test-report", "clients", "openai.yaml"))

    check("报告提供 compose/update/audit 三种模式",
          all(term in report for term in ("**compose**", "**update**", "**audit**")))
    check("三种模式都不能启动测试、部署或额外 agent",
          all(term in report for term in ("三模式禁令", "启动/批准测试", "部署", "新建 agent")))
    check("证据缺口只形成最小请求并交给项目流程",
          all(term in report for term in
              ("结构化证据缺口", "建议执行者", "最小补测范围", "Tester", "deliver-spec")))
    check("Case/Design/Attempt 链路是覆盖统计前提",
          "需求/合同版本 → Design Revision → Case ID → Attempt → Candidate Identity → Environment" in report
          and "补充观察" in report
          and "| Case ID | Design Revision | Attempt | Candidate / Environment |" in template)
    check("项目验收记录保持唯一结果真源",
          "唯一验收记录" in report
          and "第二真源" in report
          and "不在报告维护第二份完整矩阵" in template)
    check("外部执行器区分 transport 与测试状态",
          all(term in report for term in
              ("source_type", "transport_status", "transport_status=completed", "≠ `PASS`")))
    # Keep the distributed rule aligned with the independent result checks below.
    check("QA 助手设计执行不冒充独立 QA",
          report.count("同一 QA 助手兼设计与执行 ≠ 独立 QA") == 1)
    check("归一化字段保留原始状态、判据、证据和审查者",
          all(term in report for term in
              ("Case ID", "Design Revision", "Attempt", "Candidate Identity", "Raw Status",
               "Actual Observation", "Oracle Source", "Evidence References", "Evidence Validity", "Reviewer")))
    check("身份合同适用、未知或 false 无理由时不得通过",
          all(term in report for term in ("applicable=true/false/unknown", "NOT_PASS", "同源 Mock")))
    check("证据冲突不能由多数票或执行器名气解决",
          "证据冲突" in report and "多数票" in report)
    check("报告不代替 Tester 或项目接受者决定",
          all(term in report for term in ("Tester", "不满足/待决定", "报告生成")))
    check("旧报告可原地更新，不强制迁移模板布局",
          "原地更新" in report and "不强制迁 V2" in report)
    check("默认模板是一页摘要，完整矩阵按风险展开",
          "默认保持一页可扫读" in template
          and "## 按条件展开的附录" in template
          and "### 完整结果矩阵" in template)
    check("模板显式记录身份合同、冲突和最小证据请求",
          all(term in template for term in
              ("## 身份合同核验", "## 证据冲突与缺口", "### 最小证据请求",
               "self-test-report 只记录请求，不启动测试")))
    check("模板保留旧状态词和兼容影响矩阵",
          all(term in template for term in
              ("PASS", "FAIL", "BLOCKED", "NOT_RUN", "VALID", "STALE", "UNVERIFIED",
               "### 向后兼容与影响面", "不得删弱旧行为断言来获得 PASS")))
    check("触发描述明确归一化职责且禁止执行",
          "外部执行结果和证据归一化" in frontmatter
          and "不启动测试、部署或代码 review" in frontmatter)
    check("OpenAI 客户端提示词与 Skill 执行边界一致",
          all(term in openai for term in
              ("项目既有 Case、Attempt 和证据", "不启动测试、部署或额外 agent")))



def _case_test_design_profile(root, profile_name):
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    profile = json.loads(read(os.path.join(ENV_DIR, "profiles", profile_name + ".json")))
    components = [c for c in profile["components"] if c["id"] == "test-design"]
    check(profile_name + " 登记独立测试设计组件", len(components) == 1)
    if len(components) != 1:
        return
    box = Sandbox(os.path.join(root, profile_name))
    source = os.path.join(repo, "skills", "test-design")
    shutil.copytree(source, os.path.join(box.repo, "skills", "test-design"))
    box.profile(base_profile(components))
    installed = box.path(".agents", "skills", "test-design")
    rc, out = box.run("plan", "--profile", "harness", "--only", "test-design")
    check(profile_name + " 计划只读且列出测试设计", rc == 0 and "test-design" in out
          and not os.path.exists(installed), out if rc else "")
    rc, out = box.run("apply", "--profile", "harness", "--only", "test-design")
    check(profile_name + " 无其它 Skill 依赖即可安装", rc == 0, out if rc else "")
    expected = read(os.path.join(source, "SKILL.md"))
    body = os.path.join(installed, "SKILL.md")
    check(profile_name + " 正文和 frontmatter 完整匹配", os.path.isfile(body) and read(body) == expected)
    for rel, src in (("agents/openai.yaml", "clients/openai.yaml"),
                     ("assets/design-template.md", "assets/design-template.md")):
        target = os.path.join(installed, rel)
        check(profile_name + " 完整分发 " + rel,
              os.path.isfile(target) and read(target) == read(os.path.join(source, src)))
    links = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", read(body))
    check(profile_name + " 正文中的本地引用均可打开",
          bool(links) and all(os.path.isfile(os.path.join(installed, link)) for link in links))
    rc, out = box.run("check", "--profile", "harness", "--only", "test-design")
    check(profile_name + " 测试设计受管检查通过", rc == 0, out if rc else "")
    backup = box.latest_backup()
    before = box.state()
    rc, out = box.run("apply", "--profile", "harness", "--only", "test-design")
    check(profile_name + " 测试设计重复安装幂等", rc == 0 and box.state() == before, out if rc else "")
    user_note = os.path.join(installed, "user-note.md")
    write(user_note, "用户文件，恢复时保留。\n")
    rc, out = box.run("restore", "--backup", backup)
    managed_files = ("SKILL.md", "agents/openai.yaml", "assets/design-template.md")
    check(profile_name + " 首装恢复撤回全部受管文件和记录",
          rc == 0 and all(not os.path.exists(os.path.join(installed, rel)) for rel in managed_files)
          and not any(key.startswith("test-design:") for key in box.state()["components"]), out if rc else "")
    check(profile_name + " 恢复保留安装后新增的用户文件", read(user_note) == "用户文件，恢复时保留。\n")
    rc, out = box.run("apply", "--profile", "harness", "--only", "test-design")
    check(profile_name + " 恢复后可重新安装", rc == 0, out if rc else "")
    template = os.path.join(installed, "assets", "design-template.md")
    edited = read(template) + "\n用户已有设计，不能覆盖。\n"
    write(template, edited)
    rc, _out = box.run("apply", "--profile", "harness", "--only", "test-design")
    check(profile_name + " 用户设计模板修改受保护", rc == 1 and read(template) == edited)
    rc, _out = box.run("check", "--profile", "harness", "--only", "test-design")
    check(profile_name + " 用户模板漂移不能被判通过", rc == 1)


def case_test_design_distribution(root):
    _emit("\n[用例 12] test-design 可独立安装，正文与引用完整分发")
    for profile_name in ("work-mac", "work-linux", "home-mac"):
        _case_test_design_profile(root, profile_name)


def case_backward_compatibility_rules():
    print("\n[用例 10] 既有功能变更必须经过向后兼容门禁")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    implement = read(os.path.join(repo, "skills", "deliver-spec", "SKILL.md"))
    acceptance = read(os.path.join(repo, "skills", "deliver-spec", "references", "spec-acceptance.md"))
    report = read(os.path.join(repo, "skills", "self-test-report", "SKILL.md"))
    template = read(os.path.join(repo, "skills", "self-test-report", "assets", "report-template.md"))

    check("deliver-spec 明确兼容优先于可维护性",
          "Backward compatibility" in implement and "Outranks maintainability" in implement)
    check("实施计划包含影响面、旧合同、调用方与回滚",
          all(term in implement for term in
              ("real callers/entrypoints", "old observable behavior", "migration/rollback plan")))
    check("实施角色不得删弱旧行为断言",
          "must not delete or weaken old-behavior assertions" in implement)
    check("验收文档有独立 backward compatibility coverage",
          "## Backward-compatibility coverage" in acceptance)
    check("验收覆盖接口配置权限数据共享调用方和时序",
          all(term in acceptance for term in
              ("Public API/request/response", "Configuration defaults",
               "Persisted data", "Shared components", "polling/retry cadence")))
    check("无证据的兼容边界不能通过",
          "without executable evidence remains BLOCKED/NOT_RUN" in acceptance)
    check("报告 Skill 区分旧路径证据与新路径成功",
          "向后兼容优先于可维护性" in report
          and "旧路径未测" in report and "新路径通过" in report)
    check("报告模板提供兼容影响矩阵",
          "## 向后兼容与影响面" in template
          and "旧可观察合同" in template
          and "受影响调用方 / 模块" in template
          and "兼容策略与回滚" in template)
    check("模板禁止以构建或新路径替代旧行为回归",
          "不得以新路径通过、编译成功或源码检查替代旧路径和兄弟模块回归" in template)

    principles = os.path.join(repo, "skills", "engineering-principles")
    rules = read(os.path.join(principles, "rules.md"))
    digest = read(os.path.join(principles, "digest.md"))
    review = read(os.path.join(principles, "review.md"))
    check("懒惰阶梯明确兼容优先于可维护性与简洁性",
          "向后兼容优先于可维护性、去重、统一语义和代码简洁" in rules)
    check("懒惰阶梯不得授权破坏旧行为",
          "懒惰阶梯只决定满足当前需求所需的新复杂度，不能授权删除、替换或弱化既有可观察行为" in rules)
    check("lazy 标记要求保留旧合同和回归证据",
          "不能用 `lazy:` 把“破坏旧行为”包装成“简单实现”" in rules
          and "旧行为/调用方为什么不受影响或由哪条回归证据覆盖" in rules)
    check("开工门禁覆盖真实调用方旧合同与前后回归",
          all(term in rules for term in
              ("调用链与兼容合同", "真实调用方", "旧可观察行为", "生产入口对旧合同和受影响调用方做前后回归")))
    check("Hook 每轮摘要包含兼容优先和兼容证据边界",
          all(term in digest for term in
              ("**向后兼容优先**", "真实入口/调用方", "旧路径与受影响调用方回归", "构建成功或源码检查不能替代兼容证据")))
    check("必要性 review 不得建议破坏兼容",
          "不得建议破坏兼容" in review
          and "删弱旧路径与旧行为断言" in review
          and "破坏兼容的减法" in review)


def case_identity_review_gate():
    print("\n[用例 11] 身份合同核验是每次评审的必经判断")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    rules = read(os.path.join(repo, "skills", "engineering-principles", "rules.md"))
    digest = read(os.path.join(repo, "skills", "engineering-principles", "digest.md"))
    implement = read(os.path.join(repo, "skills", "deliver-spec", "SKILL.md"))
    check("每次评审自动判断适用性且不依赖用户点名",
          all(term in rules for term in ("每次代码评审", "无需用户点名", "不适用必须说明理由")))
    check("核验权威消费方与独立依据，而非同源 Mock",
          all(term in rules for term in ("权威消费方", "资源 Owner", "独立于当前 spec 与其 Mock")))
    check("缺证据不能用零缺陷替代通过，局部审查不冒充整体",
          all(term in rules for term in ("缺证据时不得宣布整体评审通过", "零 finding", "仅必要性结论不代表整体评审通过")))
    check("共用摘要同步强制入口且指向正文",
          all(term in digest for term in ("每次必须", "缺证据不得通过", "§7")))
    check("所有批次评审交接与接受都检查记录",
          all(term in implement for term in ("Every review handoff", "ordinary and staged",
                                             "rejects review completion", "not applicable with a reason")))


def case_environment_identity_assumptions():
    print("\n[用例 12] 环境与身份能力假设九维检查方法存在且被正文引用")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    principles = os.path.join(repo, "skills", "engineering-principles")
    assumptions = read(os.path.join(principles, "environment-identity-assumptions.md"))
    rules = read(os.path.join(principles, "rules.md"))
    digest = read(os.path.join(principles, "digest.md"))
    nine = ("外部依赖", "所需能力", "环境差异", "身份", "区域绑定", "配置来源",
            "规模", "拓扑", "失效方式", "兼容", "不支持", "验证证据")
    check("九维假设全覆盖", all(term in assumptions for term in nine))
    check("每条假设要求工具定位依据，不凭记忆",
          "工具实际定位" in assumptions and "不允许凭记忆" in assumptions)
    check("身份合同适用性判据：触发信号与可判不适用条件",
          all(term in assumptions for term in ("触发", "不适用", "凭据来源", "权威消费方")))
    check("适用性结论三选一：已核验/发现缺陷/证据不足不得通过",
          all(term in assumptions for term in ("已核验", "发现缺陷", "证据不足")))
    check("开工门禁正文引用九维方法",
          "environment-identity-assumptions.md" in rules and "九个维度" in rules)
    check("L1 摘要投影九维方法",
          "environment-identity-assumptions.md" in digest and "九维假设表" in digest)

def case_diagnostic_contract_gate():
    print("\n[用例 15] 通用双层诊断契约：先判适用性，缺证据不得整体通过")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    rules = read(os.path.join(repo, "skills", "engineering-principles", "rules.md"))
    digest = read(os.path.join(repo, "skills", "engineering-principles", "digest.md"))
    check("正文定义通用双层诊断契约并区分两层",
          all(term in rules for term in ("通用双层诊断契约", "第一层：适用性判断", "第二层：证据门禁")))
    check("第一层：不适用必须写明理由",
          all(term in rules for term in ("无需用户点名", "不适用必须写明理由", "理由缺失视同未判断")))
    check("第二层：要求独立权威证据，不被同源断言替代",
          all(term in rules for term in ("独立于当前 spec 及其 Mock", "权威消费方", "字段名、同源断言")))
    check("适用缺证据不得整体通过，零 finding 不替代，受限不外推",
          all(term in rules for term in ("适用但缺证据时不得宣布整体评审通过",
                                         "零 finding 不能替代完成核验", "不得外推")))
    check("身份合同作为通用契约的一个必经实例保留",
          "身份、权限、资源归属核验就是按本契约执行的一个必经实例" in rules
          and "身份合同核验是必经项" in rules)
    check("共用摘要同步通用契约入口且指向正文",
          all(term in digest for term in ("通用双层诊断契约", "每次必须", "缺证据不得通过", "§7")))




def case_development_feedback_loops():
    print("\n[用例 16] 开发反馈双环：内循环 QA 只判不修、反馈路径就绪、外环运行核验与 WIP 边界")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    spec = read(os.path.join(repo, "skills", "deliver-spec", "SKILL.md"))
    check("定义开发反馈双环且声明不恢复退役编排",
          "Development feedback loops" in spec
          and "retired orchestrator" in spec)
    check("内循环独立 QA 只判不修并复用身份合同闸门",
          "independent QA" in spec
          and "QA never repairs code, rewrites expectations, or weakens gates" in spec
          and "identity/contract check" in spec)
    check("反馈路径作为依赖扩展门禁，缺失环境只挡依赖",
          "usable feedback path" in spec
          and "blocks only dependent work" in spec)
    check("反馈路径按变更表面裁剪，非HTTP不强制引入服务并按适用性闸门记N/A",
          all(term in spec for term in
              ("sized to the change's actual surface",
               "Never add HTTP/deploy/browser checks where absent",
               "`N/A`", "applicability gate",
               "universal heavyweight process")))
    check("失败切片不释放依赖，未运行检查不算通过",
          "block dependent expansion" in spec
          and "unrun checks, test names, and Ready logs" in spec)
    check("外环对已识别候选做运行核验并按类路由",
          "verify operating conditions on the identified candidate" in spec
          and "no prod deploy" in spec)
    check("WIP 预览是反馈不是验收且不豁免门禁",
          "labeled `WIP`" in spec
          and "feedback ≠ acceptance" in spec)
    check("结构测试不证明运行时行为",
          "do not prove runtime behaviors" in spec)


def case_feedback_cadence():
    print("\n[用例 17] 反馈节奏按 Worker 可靠性选择：默认不变、独立验收保留、失败升级、证据来自项目运行记录")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    spec = read(os.path.join(repo, "skills", "deliver-spec", "SKILL.md"))
    record = read(os.path.join(repo, "skills", "deliver-spec", "references", "run-record.md"))
    check("计划列出每个 Worker 角色的反馈节奏，默认 continuous 且需确认才改",
          all(term in spec for term in
              ("feedback cadence", "`continuous`", "`final-gate`",
               "default", "after confirmation")))
    check("final-gate 不移除独立 QA、批次检查与最终验收",
          "Cadence never removes independent QA, batch checks, or final acceptance" in spec)
    check("节奏依据来自项目自身运行记录，不凭模型名或外部基准",
          "the project's own run records" in spec
          and "model branding" in spec and "external benchmarks" in spec)
    check("final-gate 候选失败按既有返修预算升级而非循环",
          all(term in spec for term in ("escalate", "`continuous`", "stronger confirmed model", "repair budget")))
    check("运行记录逐 attempt 记录请求与生效节奏及原因",
          "requested → effective feedback cadence" in record
          and "cadence reason" in record)

def case_issue_first_integration():
    print("\n[用例 19] 可复用指南留仓，每轮结果归项目 Issue")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    setup = read(os.path.join(repo, "skills/setup-aiwb/SKILL.md"))
    instructions = read(os.path.join(repo, "skills/setup-aiwb/references/integration-setup.md"))
    outline = read(os.path.join(repo, "skills/setup-aiwb/references/integration-guide.md"))
    check("保留已有指南约定及 docs/testing/integration.md 后备路径",
          "repository's existing guide" in instructions
          and "default to `docs/testing/integration.md` only when no convention exists" in instructions
          and "existing repository guide" in outline)
    check("Issue 正文管当前结论，评论保留具名执行及首次失败历史",
          "Issue description" in instructions
          and "first failures, retests" in instructions
          and "Issue comments" in outline)
    check("保留可复用指南和代码、受控原件与显式导出边界",
          "guides, cases, fixtures and tools in the repository" in instructions
          and "raw receipts in controlled" in instructions
          and "explicit result/export request" in instructions)
    check("缺写权限保留结果草稿，每轮不提交报告文件或报告专用 PR",
          "controlled result draft" in instructions
          and "report file or report-only PR for each run" in instructions
          and "write/readback status" in instructions)
    check("入口及 outline 分清指南与可变运行记录",
          "reusable integration-test guide" in setup
          and "execution results in the existing Issue" in setup
          and "rather than accumulating per-run reports here" in outline
          and "Append this record in the Issue comments" in outline)

    workflow = read(os.path.join(repo, "workflows/implement-batch.md"))
    examples = read(os.path.join(repo, "workflows/implement-batch-examples.md"))
    check("批次工作流将当前验收结论写入 Issue 正文，逐次执行写入评论",
          "spec Issue description" in workflow and "Issue comments" in workflow
          and "run ID" in workflow and "attempt ID" in workflow)
    handoff = examples.partition("```text")[2].partition("```")[0]
    check("交接示例将验收结论和执行记录交给父 agent，目标是本次 Issue",
          all(term in handoff for term in ("parent", "Issue DEMO-20", "description", "comments")))
    for name, doc in (("批次工作流", workflow), ("交接示例", examples)):
        check(name + "未恢复逐次验收文件或 runs 目录的默认路径",
              "docs/testing/spec-" not in doc and "docs/testing/runs/" not in doc)

    spec = read(os.path.join(repo, "skills/deliver-spec/SKILL.md"))
    check("deliver-spec 手册只留验证方法，本轮结果和证据链接进对应 Issue 的 attempt 评论",
          "only the reusable verification method" in spec
          and "result and evidence links" in spec
          and "attempt comment on the corresponding Issue" in spec
          and "Record results in the existing guide/case document" not in spec)
    check("deliver-spec 完成或提前停止时返回已发布的 attempt 评论直链",
          "direct link to the published attempt comment" in spec
          and "report the record path" not in spec)
    check("deliver-spec 无法发布评论时保留草稿并说明待发布",
          "controlled draft" in spec and "publication as pending" in spec)


def case_matt_pocock_source_pin():
    print("\n[用例 18] 上游 grilling 来源已固定，steelman-grill 声明运行期加载自检")
    repo = os.path.dirname(os.path.dirname(ENV_DIR))
    lock = json.loads(read(os.path.join(repo, "skills", "sources.lock.json")))
    entries = {entry["name"]: entry for entry in lock["skills"]}
    upstream = entries["matt-pocock-engineering-skills"]
    steelman = entries["steelman-grill"]
    skill = read(os.path.join(repo, "skills", "steelman-grill", "SKILL.md"))

    check("上游 checkout 固定到具体 commit 并登记 tree digest",
          re.fullmatch(r"[0-9a-f]{40}", upstream["revision"]) is not None
          and upstream["source_path"] == "skills"
          and re.fullmatch(r"[0-9a-f]{40}", upstream["tree_digest"]) is not None)
    check("硬依赖 grilling 单列 digest，便于直接定位漂移",
          "grilling" in upstream.get("depends_on", [])
          and re.fullmatch(r"[0-9a-f]{40}",
                          upstream["dependency_digests"]["grilling"]["tree_digest"]) is not None)
    check("steelman-grill 声明对 grilling 的依赖",
          "grilling" in steelman.get("depends_on", []))
    check("steelman-grill 有运行期加载自检与明确动作",
          "## 0. 开跑前的加载自检" in skill
          and "本轮使用：grilling、steelman-grill" in skill
          and "停下来告诉用户 grilling 未加载" in skill)
    check("加载自检写明 grilling 未加载时的可观测症状",
          all(term in skill for term in
              ("依赖未决答案的问题", "每题只有单行 `➡️`", "没有 🛡️/⚔️/🔑")))
    check("四段式按题展开并跟随安装版本的轮次分隔",
          "四段式**逐题**展开" in skill and "轮次分隔" in skill)
    check("来源登记写明 pin 无强制路径与已知漂移",
          "只是声明，没有强制路径" in upstream["note"]
          and "95249b0" in upstream["note"])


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
    "loaded = unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])\n"
    "print(json.dumps(walk(loaded)))\n"
)


def _parse_jobs(default_cap=12):
    raw = os.environ.get("AIWB_TEST_JOBS")
    if raw is None or raw == "":
        return max(1, min(os.cpu_count() or 1, default_cap))
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit("Invalid AIWB_TEST_JOBS=%r: expected a positive integer" % (raw,))
    if value < 1:
        raise SystemExit("Invalid AIWB_TEST_JOBS=%r: must be >= 1" % (raw,))
    return value


def _run_recorded(fn, *args):
    rec = {"lines": [], "passes": [], "fails": []}
    _LOCAL.recorder = rec
    try:
        fn(*args)
    except Exception as exc:
        rec["fails"].append(fn.__name__)
        rec["lines"].append("  ✗ %s — %s" % (fn.__name__, exc))
        rec["lines"].append(traceback.format_exc())
    finally:
        _LOCAL.recorder = None
    return rec


def _replay_recorded(rec):
    for line in rec["lines"]:
        print(line)
    PASSES.extend(rec["passes"])
    FAILS.extend(rec["fails"])


def _discover_unittest_ids(script_dir, module_name, temp_home):
    os.makedirs(temp_home, exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-B", "-c", _DISCOVER_SCRIPT, module_name],
        cwd=script_dir,
        env=isolated_env(temp_home),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "unittest discovery failed for %s (rc=%d): %s"
            % (module_name, proc.returncode, proc.stderr.strip())
        )
    test_ids = json.loads(proc.stdout)
    if not test_ids:
        raise RuntimeError("unittest discovery returned 0 tests for %s" % module_name)
    return test_ids


def _shard_ids(test_ids, shard_count):
    count = max(1, min(shard_count, len(test_ids)))
    shards = [test_ids[idx::count] for idx in range(count)]
    assert sum(len(s) for s in shards) == len(test_ids)
    return shards


def _run_subsuite_cmd(home_dir, cmd, cwd=None, extra_env=None):
    os.makedirs(home_dir, exist_ok=True)
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        env=isolated_env(home_dir, extra_env),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
    )
    return proc.returncode, proc.stdout


def _subsuite_specs():
    delivery_dir = os.path.normpath(os.path.join(ENV_DIR, "..", "delivery-check"))
    claude_dir = os.path.normpath(os.path.join(ENV_DIR, "..", "claude-confirm"))
    dispatch_dir = os.path.normpath(os.path.join(ENV_DIR, "..", "cc-dispatch"))
    return [
        {
            "slug": "delivery-check",
            "log": "delivery-check.log",
            "label": "Candidate-bound delivery and independent QA",
            "dir": delivery_dir,
            "script": os.path.join(delivery_dir, "test_delivery_check.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "behavior-replay",
            "log": "behavior-replay.log",
            "label": "Offline behavior replay: positive, negative and fault controls",
            "dir": HERE,
            "script": os.path.join(HERE, "behavior_replay", "test_replay.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "project-knowledge",
            "log": "project-knowledge.log",
            "label": "Project knowledge discovery, complete reads and scoped checks",
            "dir": HERE,
            "script": os.path.join(HERE, "test_project_knowledge.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "project-knowledge-skill",
            "log": "project-knowledge-skill.log",
            "label": "Project knowledge draft, scoped revision and review controls",
            "dir": HERE,
            "script": os.path.join(HERE, "test_project_knowledge_skill.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "knowledge-binding",
            "log": "knowledge-binding.log",
            "label": "Opt-in knowledge binding, checkout isolation and protected restore",
            "dir": HERE,
            "script": os.path.join(HERE, "test_knowledge_binding.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "knowledge-capture",
            "log": "knowledge-capture.log",
            "label": "Private knowledge capture, interruption and scoped feedback",
            "dir": HERE,
            "script": os.path.join(HERE, "test_knowledge_capture.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "knowledge-maintenance",
            "log": "knowledge-maintenance.log",
            "label": "Knowledge review, guarded correction and scoped reuse",
            "dir": HERE,
            "script": os.path.join(HERE, "test_knowledge_maintenance.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "knowledge-replay",
            "log": "knowledge-replay.log",
            "label": "Knowledge behavior, controls and client evidence",
            "dir": HERE,
            "script": os.path.join(HERE, "test_knowledge_replay.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "skill-read",
            "log": "skill-read.log",
            "label": "Project Skill selection and offline execution receipts",
            "dir": HERE,
            "script": os.path.join(HERE, "test_skill_read.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "legacy-delegation-pilot",
            "log": "legacy-delegation-pilot.log",
            "label": "旧主委托引用：已知错误被检出，正确控制与新 HOME 复测通过",
            "dir": HERE,
            "script": os.path.join(HERE, "legacy_delegation_pilot.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "dsh-knowledge",
            "log": "dsh-knowledge.log",
            "label": "DSH NEXT discovery, protected instructions and checkout isolation",
            "dir": HERE,
            "script": os.path.join(HERE, "test_dsh_knowledge.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "kimi-discovery",
            "log": "kimi-discovery.log",
            "label": "Kimi ACP 隔离协议与 Profile 缺项回归",
            "dir": HERE,
            "script": os.path.join(HERE, "kimi_discovery.py"),
            "shards": 1,
            "sub_jobs": 4,
        },
        {
            "slug": "botmux-knowledge",
            "log": "botmux-knowledge.log",
            "label": "Botmux execution-host knowledge and launch isolation",
            "dir": HERE,
            "script": os.path.join(HERE, "test_botmux_knowledge.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "aiwb-tools",
            "log": "aiwb-tools.log",
            "label": "aiwb-tools project installation, ownership, removal and release isolation",
            "dir": HERE,
            "script": os.path.join(HERE, "test_aiwb_tools.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "setup-aiwb-release",
            "log": "setup-aiwb-release.log",
            "label": "setup-aiwb release eligibility, wheel integrity and PyPI verification",
            "dir": HERE,
            "script": os.path.join(HERE, "test_setup_aiwb_release.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "setup-aiwb-distribution",
            "log": "setup-aiwb-distribution.log",
            "label": "setup-aiwb 项目接入与既有集成测试指引完整分发、升级和恢复",
            "dir": HERE,
            "script": os.path.join(HERE, "setup_aiwb_distribution.py"),
            "shards": 1,
            "sub_jobs": 3,
        },
        {
            "slug": "execution-policy",
            "log": "execution-policy.log",
            "label": "Execution policy: private authorization, scope and shared limits",
            "dir": HERE,
            "script": os.path.join(HERE, "test_execution_policy.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "task-budget",
            "log": "task-budget.log",
            "label": "Task budget: atomic reservations, recovery and receipts",
            "dir": HERE,
            "script": os.path.join(HERE, "test_task_budget.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "scoped-validation",
            "log": "scoped-validation.log",
            "label": "Scoped validation: evidence, dispatch, retry and cleanup",
            "dir": HERE,
            "script": os.path.join(HERE, "test_scoped_validation.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "validation-report",
            "log": "validation-report.log",
            "label": "Validation delivery: usage, coverage and immediate notices",
            "dir": HERE,
            "script": os.path.join(HERE, "test_validation_report.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "codex-knowledge",
            "log": "codex-knowledge.log",
            "label": "Codex knowledge discovery: user scope and checkout isolation",
            "dir": HERE,
            "script": os.path.join(HERE, "test_codex_knowledge.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "managed-preflight",
            "log": "managed-preflight.log",
            "label": "Managed preflight: presence, redaction and question decisions",
            "dir": HERE,
            "script": os.path.join(HERE, "test_managed_preflight.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "inline-skill-metadata",
            "log": "inline-skill-metadata.log",
            "label": "Skill 内联元数据、旧格式迁移、首装恢复与双头阻断",
            "dir": HERE,
            "script": os.path.join(HERE, "test_inline_skill_metadata.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "symlink-boundaries",
            "log": "symlink-boundaries.log",
            "label": "祖先目录符号链接边界：apply / --force / stale_copies / config_block / restore",
            "dir": HERE,
            "script": os.path.join(HERE, "test_symlink_boundaries.py"),
            "module": "test_symlink_boundaries",
            "shards": 3,
            "sub_jobs": 1,
        },
        {
            "slug": "claude-knowledge",
            "log": "claude-knowledge.log",
            "label": "Claude 项目知识：工作树、作用域、隔离与撤销",
            "dir": HERE,
            "script": os.path.join(HERE, "test_claude_knowledge.py"),
            "module": "test_claude_knowledge",
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "claude-confirm-lifecycle",
            "log": "claude-confirm-lifecycle.log",
            "label": "Claude 确认 hook：隔离安装、检查和受管回滚",
            "dir": HERE,
            "script": os.path.join(HERE, "test_claude_confirm.py"),
            "module": "test_claude_confirm",
            "shards": 2,
            "sub_jobs": 1,
        },
        {
            "slug": "claude-confirm-hook",
            "log": "claude-confirm-hook.log",
            "label": "Claude 确认 hook：输入决策和调用协议",
            "dir": claude_dir,
            "script": os.path.join(claude_dir, "test_confirm.py"),
            "module": "test_confirm",
            "shards": 3,
            "sub_jobs": 1,
        },
        {
            "slug": "test-cc-dispatch",
            "log": "test_cc_dispatch.py.log",
            "label": "cc-dispatch: test_cc_dispatch.py",
            "dir": dispatch_dir,
            "script": os.path.join(dispatch_dir, "test_cc_dispatch.py"),
            "shards": 1,
            "sub_jobs": 1,
        },
        {
            "slug": "test-install-cc-dispatch",
            "log": "test_install_cc_dispatch.py.log",
            "label": "cc-dispatch: test_install_cc_dispatch.py",
            "dir": dispatch_dir,
            "script": os.path.join(dispatch_dir, "test_install_cc_dispatch.py"),
            "module": "test_install_cc_dispatch",
            "shards": 4,
            "sub_jobs": 1,
        },
    ]


def _run_sequential(root):
    case_skill_overwrite(os.path.join(root, "c1"))
    case_restore(os.path.join(root, "c2"))
    case_duplicates(os.path.join(root, "c3"))
    case_tools(os.path.join(root, "c4"))
    case_stale_and_force(os.path.join(root, "c5"))
    case_symlink_adoption(os.path.join(root, "c6a"))
    case_update_rollback_keeps_record(os.path.join(root, "c6b"))
    case_discovery_errors_and_timeout(os.path.join(root, "c6c"), parallel=False)
    case_profile_selection(os.path.join(root, "c7"))
    case_implement_batch_distribution(os.path.join(root, "c8"))
    case_self_test_report_distribution(os.path.join(root, "c9"))
    case_self_test_report_v2_contract()
    case_skill_install_with(os.path.join(root, "c13"))
    case_test_design_distribution(os.path.join(root, "c12"))
    case_backward_compatibility_rules()
    case_identity_review_gate()
    case_environment_identity_assumptions()
    case_diagnostic_contract_gate()
    case_development_feedback_loops()
    case_feedback_cadence()
    case_issue_first_integration()
    case_matt_pocock_source_pin()
    for spec in _subsuite_specs():
        home_dir = os.path.join(root, "subsuites", spec["slug"])
        rc, out = _run_subsuite_cmd(
            home_dir,
            [sys.executable, "-B", spec["script"]],
            cwd=spec["dir"],
            extra_env={"AIWB_TEST_JOBS": "1"},
        )
        write(os.path.join(root, spec["log"]), out)
        check(spec["label"], rc == 0, out if rc else "")


def _run_parallel(root, jobs):
    # Prepare isolated inline sandbox tasks (pure-Python doc/in-proc cases run
    # on main thread outside the pool so redirect_stdout/sys.stdout never race).
    inline_tasks = [
        ("c1", case_skill_overwrite, (os.path.join(root, "c1"),)),
        ("c2", case_restore, (os.path.join(root, "c2"),)),
        ("c3", case_duplicates, (os.path.join(root, "c3"),)),
        ("c4", case_tools, (os.path.join(root, "c4"),)),
        ("c5", case_stale_and_force, (os.path.join(root, "c5"),)),
        ("c6a", case_symlink_adoption, (os.path.join(root, "c6a"),)),
        ("c6b", case_update_rollback_keeps_record, (os.path.join(root, "c6b"),)),
        ("c6c", case_discovery_errors_and_timeout, (os.path.join(root, "c6c"), True)),
        ("c8-work-mac-can", _case_implement_batch_profile_canonical, (os.path.join(root, "c8"), "work-mac")),
        ("c8-work-mac-leg", _case_implement_batch_profile_legacy, (os.path.join(root, "c8"), "work-mac")),
        ("c8-work-linux-can", _case_implement_batch_profile_canonical, (os.path.join(root, "c8"), "work-linux")),
        ("c8-work-linux-leg", _case_implement_batch_profile_legacy, (os.path.join(root, "c8"), "work-linux")),
        ("c8-home-mac-can", _case_implement_batch_profile_canonical, (os.path.join(root, "c8"), "home-mac")),
        ("c8-home-mac-leg", _case_implement_batch_profile_legacy, (os.path.join(root, "c8"), "home-mac")),
        ("c9-work-mac", _case_self_test_report_profile, (os.path.join(root, "c9"), "work-mac")),
        ("c9-work-linux", _case_self_test_report_profile, (os.path.join(root, "c9"), "work-linux")),
        ("c9-home-mac", _case_self_test_report_profile, (os.path.join(root, "c9"), "home-mac")),
        ("c13", case_skill_install_with, (os.path.join(root, "c13"),)),
        ("c12-work-mac", _case_test_design_profile, (os.path.join(root, "c12"), "work-mac")),
        ("c12-work-linux", _case_test_design_profile, (os.path.join(root, "c12"), "work-linux")),
        ("c12-home-mac", _case_test_design_profile, (os.path.join(root, "c12"), "home-mac")),
    ]
    subsuite_specs = _subsuite_specs()

    # Build external subsuite commands (sharding heavy unittest suites cleanly).
    subsuite_work = []
    for spec in subsuite_specs:
        shard_count = min(spec["shards"], jobs) if spec.get("module") else 1
        if shard_count > 1:
            disc_home = os.path.join(root, "discover", spec["slug"])
            test_ids = _discover_unittest_ids(spec["dir"], spec["module"], disc_home)
            shards = _shard_ids(test_ids, shard_count)
            items = []
            for idx, shard in enumerate(shards, 1):
                home_dir = os.path.join(root, "subsuites", "%s-shard-%d" % (spec["slug"], idx))
                cmd = [sys.executable, "-B", "-m", "unittest", *shard]
                items.append((idx, home_dir, cmd, spec["dir"], {"AIWB_TEST_JOBS": "1"}))
            subsuite_work.append((spec, items))
        else:
            home_dir = os.path.join(root, "subsuites", spec["slug"])
            sub_jobs = str(min(spec["sub_jobs"], jobs))
            cmd = [sys.executable, "-B", spec["script"]]
            subsuite_work.append((spec, [(1, home_dir, cmd, spec["dir"], {"AIWB_TEST_JOBS": sub_jobs})]))

    # Submit heaviest shards first for better load balancing, while preserving
    # deterministic output replay order below.
    inline_futures = {}
    subsuite_futures = {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        # Submit sharded suites & slower subsuites first.
        for spec, items in sorted(subsuite_work, key=lambda pair: len(pair[1]), reverse=True):
            subsuite_futures[spec["slug"]] = [
                (idx, pool.submit(_run_subsuite_cmd, home_dir, cmd, cwd, extra_env))
                for idx, home_dir, cmd, cwd, extra_env in items
            ]
        # Submit inline sandbox cases (c8/c4 first, then rest).
        priority = {"c4": 0, "c8-work-mac-can": 1, "c8-work-linux-can": 1, "c8-home-mac-can": 1, "c5": 2}
        for key, fn, args in sorted(inline_tasks, key=lambda item: priority.get(item[0], 10)):
            inline_futures[key] = pool.submit(_run_recorded, fn, *args)

        # Wait for all worker tasks to finish before replaying deterministically.
        inline_results = {key: fut.result() for key, fut in inline_futures.items()}
        subsuite_results = {
            slug: [(idx, fut.result()) for idx, fut in futs]
            for slug, futs in subsuite_futures.items()
        }

    # Replay inline cases and run fast in-process cases in exact original order.
    for key in ("c1", "c2", "c3", "c4", "c5", "c6a", "c6b", "c6c"):
        _replay_recorded(inline_results[key])
    case_profile_selection(os.path.join(root, "c7"))
    _case_implement_batch_docs()
    for profile_name in ("work-mac", "work-linux", "home-mac"):
        _replay_recorded(inline_results["c8-%s-can" % profile_name])
        _replay_recorded(inline_results["c8-%s-leg" % profile_name])
    print("\n[用例 9] self-test-report 独立安装与 deliver-spec 报告引用")
    for profile_name in ("work-mac", "work-linux", "home-mac"):
        _replay_recorded(inline_results["c9-%s" % profile_name])
    case_self_test_report_v2_contract()
    _replay_recorded(inline_results["c13"])
    print("\n[用例 12] test-design 可独立安装，正文与引用完整分发")
    for profile_name in ("work-mac", "work-linux", "home-mac"):
        _replay_recorded(inline_results["c12-%s" % profile_name])
    case_backward_compatibility_rules()
    case_identity_review_gate()
    case_environment_identity_assumptions()
    case_diagnostic_contract_gate()
    case_development_feedback_loops()
    case_feedback_cadence()
    case_issue_first_integration()
    case_matt_pocock_source_pin()

    for spec in subsuite_specs:
        shard_outcomes = subsuite_results[spec["slug"]]
        if len(shard_outcomes) == 1:
            rc, out = shard_outcomes[0][1]
            write(os.path.join(root, spec["log"]), out)
            check(spec["label"], rc == 0, out if rc else "")
        else:
            combined = []
            failures = []
            for idx, (rc, out) in shard_outcomes:
                header = "=== shard %d/%d (rc=%d) ===" % (idx, len(shard_outcomes), rc)
                combined.append(header + "\n" + out)
                if rc != 0:
                    failures.append(header + "\n" + out)
            write(os.path.join(root, spec["log"]), "\n".join(combined))
            check(spec["label"], not failures, "\n".join(failures))


def main():
    summary = os.environ.pop("AIWB_REGRESSION_SUMMARY", None)
    jobs = _parse_jobs()
    root = tempfile.mkdtemp(prefix="aiwb-env-regression-")
    print("沙盒根目录：%s" % root)
    if jobs <= 1:
        _run_sequential(root)
    else:
        _run_parallel(root, jobs)
    print("\n通过 %d 项，失败 %d 项" % (len(PASSES), len(FAILS)))
    if FAILS:
        if summary:
            # Only report the check name, never the subprocess log or traceback.
            first = html.escape(FAILS[0].partition("\n")[0][:240])
            with open(summary, "a", encoding="utf-8") as stream:
                print(f"Failed checks: {len(FAILS)}. First failure: <code>{first}</code>", file=stream)
        for name in FAILS:
            print("  失败：%s" % name)
        print("沙盒保留在 %s，自己进去看" % root)
        return 1
    shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
