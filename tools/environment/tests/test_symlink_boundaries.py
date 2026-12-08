#!/usr/bin/env python3
"""Regression checks for ancestor-symlink boundaries in env.py apply and restore."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from regression import DEMO_SKILL, SKILL_BODY, Sandbox, base_profile, read, write


def snapshot_tree(root):
    result = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        for name in sorted(dirnames):
            full = os.path.join(dirpath, name)
            rel = name if rel_dir == "." else os.path.join(rel_dir, name)
            result["dir:" + rel] = os.readlink(full) if os.path.islink(full) else None
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = name if rel_dir == "." else os.path.join(rel_dir, name)
            result["file:" + rel] = (
                ("symlink", os.readlink(full))
                if os.path.islink(full)
                else ("file", Path(full).read_bytes())
            )
    return result


def skill_with_companion(stale=None):
    comp = json.loads(json.dumps(DEMO_SKILL))
    comp["clients"]["shared"]["files"] = {
        "agents/openai.yaml": "skills/demo-skill/clients/openai.yaml",
    }
    if stale is not None:
        comp["stale_copies"] = stale
    return comp


def load_sandbox_env(box):
    module_path = os.path.join(box.env_dir, "env.py")
    spec = importlib.util.spec_from_file_location("sandbox_env_symlink_boundary", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SymlinkBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="aiwb-symlink-boundary-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def make_box(self, name, components, clients=None):
        box = Sandbox(str(self.root / name))
        write(
            os.path.join(box.repo, "skills", "demo-skill", "clients", "openai.yaml"),
            "policy:\n  allow_implicit_invocation: false\n",
        )
        box.profile(base_profile(components, clients=clients))
        return box

    def test_skill_parent_symlink_missing_target_blocks_normal_and_force(self):
        box = self.make_box("missing", [skill_with_companion()])
        external = self.root / "external-empty"
        external.mkdir()
        skill_dir = box.path(".agents", "skills", "demo-skill")
        os.symlink(str(external), skill_dir)
        before = snapshot_tree(external)

        for argv in (
            ("plan", "--profile", "harness"),
            ("check", "--profile", "harness"),
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertIn("父目录", out)
            if argv[0] != "plan":
                self.assertEqual(rc, 1, out)
            self.assertEqual(snapshot_tree(external), before, argv)
            self.assertFalse(
                os.path.lexists(box.path(".claude", "skills", "demo-skill")),
                "blocked skill must not create client link: %r" % (argv,),
            )

    def test_skill_parent_symlink_matching_content_detected_before_noop(self):
        box = self.make_box("matching", [skill_with_companion()])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)

        external = self.root / "external-matching"
        skill_dir = box.path(".agents", "skills", "demo-skill")
        shutil.move(skill_dir, str(external))
        os.symlink(str(external), skill_dir)
        before = snapshot_tree(external)

        for argv in (
            ("plan", "--profile", "harness"),
            ("check", "--profile", "harness"),
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertIn("父目录", out, argv)
            if argv[0] != "plan":
                self.assertEqual(rc, 1, argv)
            self.assertEqual(snapshot_tree(external), before, argv)

    def test_skill_parent_symlink_recorded_digest_hit_with_updated_source_blocks(self):
        box = self.make_box("recorded-hit", [skill_with_companion()])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)

        external = self.root / "external-v1"
        skill_dir = box.path(".agents", "skills", "demo-skill")
        shutil.move(skill_dir, str(external))
        os.symlink(str(external), skill_dir)
        before = snapshot_tree(external)

        # Desired content changes while external file still matches recorded sha256.
        write(os.path.join(box.repo, "skills", "demo-skill", "SKILL.md"), SKILL_BODY + "第二版。\n")
        write(
            os.path.join(box.repo, "skills", "demo-skill", "clients", "openai.yaml"),
            "policy:\n  allow_implicit_invocation: true\n",
        )

        for argv in (
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertEqual(snapshot_tree(external), before, argv)

    def test_companion_nested_parent_symlink_and_link_from_parent_symlink_block(self):
        box = self.make_box("nested-and-link", [skill_with_companion()])
        external_agents = self.root / "external-agents"
        external_agents.mkdir()
        external_claude = self.root / "external-claude-skills"
        external_claude.mkdir()

        skill_dir = Path(box.path(".agents", "skills", "demo-skill"))
        skill_dir.mkdir(parents=True)
        os.symlink(str(external_agents), str(skill_dir / "agents"))

        claude_skills = box.path(".claude", "skills")
        shutil.rmtree(claude_skills)
        os.symlink(str(external_claude), claude_skills)

        before_agents = snapshot_tree(external_agents)
        before_claude = snapshot_tree(external_claude)

        for argv in (
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertEqual(snapshot_tree(external_agents), before_agents, argv)
            self.assertEqual(snapshot_tree(external_claude), before_claude, argv)

        # Even when ~/.claude/skills is a real directory, a blocked companion file
        # must still prevent creating the client link to an incomplete skill dir.
        box2 = self.make_box("companion-blocks-link", [skill_with_companion()])
        external_agents2 = self.root / "external-agents-2"
        external_agents2.mkdir()
        skill_dir2 = Path(box2.path(".agents", "skills", "demo-skill"))
        skill_dir2.mkdir(parents=True)
        os.symlink(str(external_agents2), str(skill_dir2 / "agents"))
        for argv in (
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box2.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertFalse(
                os.path.lexists(box2.path(".claude", "skills", "demo-skill")),
                "blocked companion file must not create client link: %r" % (argv,),
            )

    def test_stale_copies_parent_symlink_and_nested_subdir_symlink_block(self):
        # Case 1: parent directory of stale_copies is a symlink to an external directory.
        box = self.make_box("stale-parent", [skill_with_companion(stale=["~/.codex/skills/demo-skill"])])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)

        external_codex = self.root / "external-codex-skills"
        (external_codex / "demo-skill").mkdir(parents=True)
        shutil.copy2(
            box.path(".agents", "skills", "demo-skill", "SKILL.md"),
            str(external_codex / "demo-skill" / "SKILL.md"),
        )
        os.makedirs(box.path(".codex"), exist_ok=True)
        os.symlink(str(external_codex), box.path(".codex", "skills"))
        before = snapshot_tree(external_codex)

        for argv in (
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertEqual(snapshot_tree(external_codex), before, argv)

        # Case 2: real stale_dir contains a symlinked subdirectory.
        box2 = self.make_box("stale-subdir", [skill_with_companion(stale=["~/.codex/skills/demo-skill"])])
        rc, out = box2.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)

        external_refs = self.root / "external-refs"
        external_refs.mkdir()
        write(str(external_refs / "keep.md"), "do not delete\n")
        stale_dir = Path(box2.path(".codex", "skills", "demo-skill"))
        stale_dir.mkdir(parents=True)
        shutil.copy2(
            box2.path(".agents", "skills", "demo-skill", "SKILL.md"),
            str(stale_dir / "SKILL.md"),
        )
        os.symlink(str(external_refs), str(stale_dir / "refs"))
        before_refs = snapshot_tree(external_refs)

        for argv in (
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box2.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("符号链接子目录", out)
            self.assertEqual(snapshot_tree(external_refs), before_refs, argv)
            self.assertTrue((stale_dir / "SKILL.md").is_file())

    def test_config_block_parent_and_leaf_symlinks_block_normal_and_force(self):
        comp = {
            "id": "demo-nested-block",
            "type": "config_block",
            "path": "~/.config/demo/rc",
            "why": "boundary test",
            "body": ["export BOUNDARY_TEST=1"],
        }
        box = self.make_box("cfg-parent", [comp])
        external = self.root / "external-cfg"
        external.mkdir()
        os.makedirs(box.path(".config"), exist_ok=True)
        os.symlink(str(external), box.path(".config", "demo"))

        # Missing file under symlinked parent.
        before = snapshot_tree(external)
        for argv in (
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertEqual(snapshot_tree(external), before, argv)

        # Already matching block inside symlinked parent still blocks before noop.
        write(
            str(external / "rc"),
            "# ai-workbench:demo-nested-block BEGIN\nexport BOUNDARY_TEST=1\n# ai-workbench:demo-nested-block END\n",
        )
        before_match = snapshot_tree(external)
        for argv in (
            ("check", "--profile", "harness"),
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertEqual(snapshot_tree(external), before_match, argv)

        # Leaf symlink for config_block also blocks normal and --force.
        box2 = self.make_box("cfg-leaf", [comp])
        external_rc = self.root / "external-leaf.rc"
        write(str(external_rc), "export KEEP=1\n")
        os.makedirs(box2.path(".config", "demo"), exist_ok=True)
        os.symlink(str(external_rc), box2.path(".config", "demo", "rc"))
        for argv in (
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box2.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("符号链接", out)
            self.assertEqual(read(str(external_rc)), "export KEEP=1\n")

    def test_restore_blocks_when_parent_becomes_symlink_after_apply(self):
        cfg_comp = {
            "id": "demo-nested-block",
            "type": "config_block",
            "path": "~/.config/demo/rc",
            "why": "restore boundary test",
            "body": ["export BOUNDARY_TEST=1"],
        }
        box = self.make_box("restore-parent", [skill_with_companion(), cfg_comp])
        os.makedirs(box.path(".config", "demo"), exist_ok=True)
        write(box.path(".config", "demo", "rc"), "export ORIGINAL=1\n")
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup = box.latest_backup()

        # After apply, move managed parent directories out and replace with symlinks.
        external_skill = self.root / "external-restored-skill"
        shutil.move(box.path(".agents", "skills", "demo-skill"), str(external_skill))
        os.symlink(str(external_skill), box.path(".agents", "skills", "demo-skill"))

        external_cfg = self.root / "external-restored-cfg"
        shutil.move(box.path(".config", "demo"), str(external_cfg))
        os.symlink(str(external_cfg), box.path(".config", "demo"))

        before_skill = snapshot_tree(external_skill)
        before_cfg = snapshot_tree(external_cfg)

        for argv in (
            ("restore", "--backup", backup, "--dry-run"),
            ("restore", "--backup", backup),
            ("restore", "--backup", backup, "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertEqual(snapshot_tree(external_skill), before_skill, argv)
            self.assertEqual(snapshot_tree(external_cfg), before_cfg, argv)

    def test_restore_overwritten_and_stale_files_never_write_into_symlinked_parent_or_leaf(self):
        # 1) Stale copy deleted during apply; parent later becomes a symlink -> restore must not create files outside.
        box = self.make_box("restore-stale", [skill_with_companion(stale=["~/.codex/skills/demo-skill"])])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        stale_dir = Path(box.path(".codex", "skills", "demo-skill"))
        stale_dir.mkdir(parents=True)
        shutil.copy2(box.path(".agents", "skills", "demo-skill", "SKILL.md"), str(stale_dir / "SKILL.md"))
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup = box.latest_backup()

        external_codex = self.root / "external-codex-restore"
        external_codex.mkdir()
        shutil.rmtree(box.path(".codex", "skills"))
        os.symlink(str(external_codex), box.path(".codex", "skills"))
        before_codex = snapshot_tree(external_codex)

        for argv in (
            ("restore", "--backup", backup),
            ("restore", "--backup", backup, "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertEqual(snapshot_tree(external_codex), before_codex, argv)

        # 2) Existing file overwritten with --force; later replaced with a leaf symlink -> restore --force replaces
        # the leaf symlink itself without overwriting the external victim file.
        box2 = self.make_box("restore-leaf-force", [DEMO_SKILL])
        target = box2.path(".agents", "skills", "demo-skill", "SKILL.md")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        write(target, "original user content\n")
        rc, out = box2.run("apply", "--profile", "harness", "--force")
        self.assertEqual(rc, 0, out)
        backup2 = box2.latest_backup()

        victim = self.root / "external-victim.md"
        write(str(victim), "victim must stay intact\n")
        os.unlink(target)
        os.symlink(str(victim), target)

        rc, out = box2.run("restore", "--backup", backup2, "--force")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.islink(target))
        self.assertEqual(read(target), "original user content\n")
        self.assertEqual(read(str(victim)), "victim must stay intact\n")

    def test_prewrite_recheck_blocks_post_plan_symlink_swap(self):
        cfg_comp = {
            "id": "demo-nested-block",
            "type": "config_block",
            "path": "~/.config/demo/rc",
            "why": "toctou test",
            "body": ["export TOCTOU=1"],
        }
        box = self.make_box("toctou", [skill_with_companion(stale=["~/.codex/skills/demo-skill"]), cfg_comp])
        os.makedirs(box.path(".config", "demo"), exist_ok=True)
        write(box.path(".config", "demo", "rc"), "export BASE=1\n")
        stale_dir = Path(box.path(".codex", "skills", "demo-skill"))
        stale_dir.mkdir(parents=True)
        # Prepare matching SKILL.md inside stale_dir so plan schedules removal.
        external_skill = self.root / "external-toctou-skill"
        external_skill.mkdir()
        external_cfg = self.root / "external-toctou-cfg"
        external_cfg.mkdir()
        external_stale = self.root / "external-toctou-stale"
        (external_stale / "demo-skill").mkdir(parents=True)
        write(str(external_stale / "demo-skill" / "SKILL.md"), "keep external stale\n")

        with mock.patch.dict(os.environ, {"HOME": box.home}):
            env = load_sandbox_env(box)
            env.STATE_DIR = os.path.join(box.home, ".ai-workbench", "environment")
            env.BACKUP_ROOT = os.path.join(env.STATE_DIR, "backups")
            env.STATE_PATH = os.path.join(env.STATE_DIR, "state.json")
            desired_skill = env.render_skill(
                read(os.path.join(box.repo, "skills", "demo-skill", "clients", "shared.frontmatter.md")),
                read(os.path.join(box.repo, "skills", "demo-skill", "SKILL.md")),
            )
            write(str(stale_dir / "SKILL.md"), desired_skill)
            ctx = env.Context(env.load_profile("harness"), "harness")
            plan = env.build_plan(ctx, set())
            actions = {cid: action for cid, _summary, action in plan.changes}
            self.assertIn("demo-skill:shared", actions)
            self.assertIn("demo-skill:stale0", actions)
            self.assertIn("demo-nested-block", actions)

            # Swap planned directories to external symlinks after plan() succeeded.
            os.symlink(str(external_skill), box.path(".agents", "skills", "demo-skill"))
            shutil.rmtree(box.path(".config", "demo"))
            os.symlink(str(external_cfg), box.path(".config", "demo"))
            shutil.rmtree(box.path(".codex", "skills"))
            os.symlink(str(external_stale), box.path(".codex", "skills"))

            before_skill = snapshot_tree(external_skill)
            before_cfg = snapshot_tree(external_cfg)
            before_stale = snapshot_tree(external_stale)

            for cid in ("demo-skill:shared", "demo-nested-block", "demo-skill:stale0"):
                with self.assertRaises(RuntimeError, msg=cid):
                    actions[cid]()

            self.assertEqual(snapshot_tree(external_skill), before_skill)
            self.assertEqual(snapshot_tree(external_cfg), before_cfg)
            self.assertEqual(snapshot_tree(external_stale), before_stale)

    def test_claude_confirm_parent_symlink_blocks_apply_and_restore(self):
        source = HERE.parents[1] / "claude-confirm" / "confirm.py"
        comp = {
            "id": "claude-confirm",
            "type": "claude_confirm",
            "opt_in": True,
            "source": "tools/claude-confirm/confirm.py",
            "path": "~/.local/share/ai-workbench/hooks/claude-confirm.py",
            "settings": "~/.claude/settings.json",
        }
        box = self.make_box("claude-parent", [comp], clients={"claude": {"hook_files": ["~/.claude/settings.json"]}})
        copied = Path(box.repo) / "tools/claude-confirm/confirm.py"
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copied)

        # Symlinked ~/.claude parent blocks apply and --force without touching external dir.
        external_claude = self.root / "external-claude"
        external_claude.mkdir()
        shutil.rmtree(box.path(".claude"))
        os.symlink(str(external_claude), box.path(".claude"))
        before_claude = snapshot_tree(external_claude)
        for argv in (
            ("apply", "--profile", "harness", "--only", "claude-confirm"),
            ("apply", "--profile", "harness", "--only", "claude-confirm", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("symlink", out)
            self.assertEqual(snapshot_tree(external_claude), before_claude, argv)

        # Install normally, then turn ~/.claude into a symlink before restore.
        box2 = self.make_box("claude-restore", [comp], clients={"claude": {"hook_files": ["~/.claude/settings.json"]}})
        copied2 = Path(box2.repo) / "tools/claude-confirm/confirm.py"
        copied2.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copied2)
        rc, out = box2.run("apply", "--profile", "harness", "--only", "claude-confirm")
        self.assertEqual(rc, 0, out)
        backup = box2.latest_backup()

        external_claude2 = self.root / "external-claude-restore"
        shutil.move(box2.path(".claude"), str(external_claude2))
        os.symlink(str(external_claude2), box2.path(".claude"))
        before_claude2 = snapshot_tree(external_claude2)
        for argv in (
            ("restore", "--backup", backup),
            ("restore", "--backup", backup, "--force"),
        ):
            rc, out = box2.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("父目录", out)
            self.assertEqual(snapshot_tree(external_claude2), before_claude2, argv)
            # Hook script is preserved while hook registration could not be restored.
            self.assertTrue(os.path.isfile(box2.path(".local", "share", "ai-workbench", "hooks", "claude-confirm.py")))

    def test_tmpdir_inside_home_does_not_truncate_home_boundary(self):
        comp = {
            "id": "demo-tmp-block",
            "type": "config_block",
            "path": "~/.tmp/demo/rc",
            "why": "TMPDIR inside HOME must still stop at HOME",
            "body": ["export TMP_BOUNDARY=1"],
        }
        box = self.make_box("tmpdir-in-home", [comp])
        external_tmp = self.root / "external-tmp"
        external_tmp.mkdir()
        os.symlink(str(external_tmp), box.path(".tmp"))
        before = snapshot_tree(external_tmp)

        with mock.patch.dict(os.environ, {"HOME": box.home, "TMPDIR": box.path(".tmp")}):
            env = load_sandbox_env(box)
            target = box.path(".tmp", "demo", "rc")
            self.assertEqual(env.trusted_root_for(target), os.path.abspath(box.home))
            self.assertEqual(env.symlink_ancestor(target), os.path.abspath(box.path(".tmp")))

        for argv in (
            ("plan", "--profile", "harness"),
            ("check", "--profile", "harness"),
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv, env_extra={"TMPDIR": box.path(".tmp")})
            self.assertIn("父目录", out, argv)
            if argv[0] != "plan":
                self.assertEqual(rc, 1, out)
            self.assertEqual(snapshot_tree(external_tmp), before, argv)

    def test_state_and_backup_symlink_boundary_blocks_apply_and_restore(self):
        # 1) Symlinked ~/.ai-workbench blocks apply BEFORE mutating any component.
        box = self.make_box("state-parent-symlink", [DEMO_SKILL])
        external_state = self.root / "external-state"
        external_state.mkdir()
        os.symlink(str(external_state), box.path(".ai-workbench"))
        before_state = snapshot_tree(external_state)
        for argv in (
            ("apply", "--profile", "harness"),
            ("apply", "--profile", "harness", "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("边界检查失败", out)
            self.assertEqual(snapshot_tree(external_state), before_state, argv)
            self.assertFalse(os.path.lexists(box.path(".agents", "skills", "demo-skill", "SKILL.md")), argv)
            self.assertFalse(os.path.lexists(box.path(".claude", "skills", "demo-skill")), argv)

        # 2) Symlinked backups dir or state.json blocks apply before any component write.
        box2 = self.make_box("backup-dir-symlink", [DEMO_SKILL])
        external_bak = self.root / "external-backups"
        external_bak.mkdir()
        os.makedirs(box2.path(".ai-workbench", "environment"), exist_ok=True)
        os.symlink(str(external_bak), box2.path(".ai-workbench", "environment", "backups"))
        before_bak = snapshot_tree(external_bak)
        rc, out = box2.run("apply", "--profile", "harness")
        self.assertEqual(rc, 1, out)
        self.assertEqual(snapshot_tree(external_bak), before_bak)
        self.assertFalse(os.path.lexists(box2.path(".agents", "skills", "demo-skill", "SKILL.md")))

        box3 = self.make_box("state-file-symlink", [DEMO_SKILL])
        external_state_file = self.root / "external-state.json"
        write(str(external_state_file), '{"components": {}}\n')
        os.makedirs(box3.path(".ai-workbench", "environment"), exist_ok=True)
        os.symlink(str(external_state_file), box3.path(".ai-workbench", "environment", "state.json"))
        rc, out = box3.run("apply", "--profile", "harness")
        self.assertEqual(rc, 1, out)
        self.assertEqual(read(str(external_state_file)), '{"components": {}}\n')
        self.assertFalse(os.path.lexists(box3.path(".agents", "skills", "demo-skill", "SKILL.md")))

        # 3) Restore rejects symlinked state/backup root and symlinked backup entry dir.
        box4 = self.make_box("restore-state-boundary", [DEMO_SKILL])
        rc, out = box4.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup = box4.latest_backup()
        external_bak_dir = self.root / "external-bak-entry"
        shutil.move(box4.path(".ai-workbench", "environment", "backups", backup), str(external_bak_dir))
        os.symlink(str(external_bak_dir), box4.path(".ai-workbench", "environment", "backups", backup))
        for argv in (
            ("restore", "--backup", backup, "--dry-run"),
            ("restore", "--backup", backup),
            ("restore", "--backup", backup, "--force"),
        ):
            rc, out = box4.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("符号链接", out)
            self.assertTrue(os.path.isfile(box4.path(".agents", "skills", "demo-skill", "SKILL.md")), argv)

        # Restore backup entry back to real dir, then symlink ~/.ai-workbench itself.
        os.unlink(box4.path(".ai-workbench", "environment", "backups", backup))
        shutil.move(str(external_bak_dir), box4.path(".ai-workbench", "environment", "backups", backup))
        external_root = self.root / "external-state-root"
        shutil.move(box4.path(".ai-workbench"), str(external_root))
        os.symlink(str(external_root), box4.path(".ai-workbench"))
        for argv in (
            ("restore", "--backup", backup, "--dry-run"),
            ("restore", "--backup", backup),
            ("restore", "--backup", backup, "--force"),
        ):
            rc, out = box4.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("边界检查失败", out)
            self.assertTrue(os.path.isfile(box4.path(".agents", "skills", "demo-skill", "SKILL.md")), argv)

    def test_restore_checks_boundary_before_reading_unreadable_external_file(self):
        cfg_comp = {
            "id": "demo-nested-block",
            "type": "config_block",
            "path": "~/.config/demo/rc",
            "why": "restore order test",
            "body": ["export STILL_RESTORED=1"],
        }
        # Place cfg_comp before DEMO_SKILL so reverse restore hits DEMO_SKILL first.
        box = self.make_box("restore-unreadable", [cfg_comp, DEMO_SKILL])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup = box.latest_backup()

        external_skill = self.root / "external-unreadable-skill"
        shutil.move(box.path(".agents", "skills", "demo-skill"), str(external_skill))
        unreadable = external_skill / "SKILL.md"
        os.chmod(str(unreadable), 0o000)
        self.addCleanup(lambda p=str(unreadable): os.path.exists(p) and os.chmod(p, 0o644))
        os.symlink(str(external_skill), box.path(".agents", "skills", "demo-skill"))

        # Dry-run must NOT crash with PermissionError and must inspect subsequent entries.
        rc, out = box.run("restore", "--backup", backup, "--dry-run")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("PermissionError", out)
        self.assertIn("越界未读取", out)
        self.assertIn("demo-nested-block", out)

        # Actual restore skips the symlinked skill cleanly and still restores demo-nested-block.
        rc, out = box.run("restore", "--backup", backup)
        self.assertEqual(rc, 1, out)
        self.assertNotIn("PermissionError", out)
        self.assertIn("越界未读取", out)
        self.assertFalse(os.path.exists(box.path(".config", "demo", "rc")))
        self.assertFalse(os.path.exists(box.path(".config", "demo")))
        self.assertTrue(os.path.exists(str(unreadable)))

    def test_config_block_first_install_created_dirs_removed_on_restore(self):
        comp = {
            "id": "demo-deep-block",
            "type": "config_block",
            "path": "~/.config/demo/sub/rc",
            "why": "first-install created dir cleanup",
            "body": ["export DEEP_BLOCK=1"],
        }
        # 1) All newly created parent directories are empty on restore -> removed inner-to-outer.
        box = self.make_box("cfg-created-dirs-clean", [comp])
        self.assertFalse(os.path.exists(box.path(".config")))
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.isfile(box.path(".config", "demo", "sub", "rc")))
        backup = box.latest_backup()

        rc, out = box.run("restore", "--backup", backup)
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(box.path(".config", "demo", "sub", "rc")))
        self.assertFalse(os.path.exists(box.path(".config", "demo", "sub")))
        self.assertFalse(os.path.exists(box.path(".config", "demo")))
        self.assertFalse(os.path.exists(box.path(".config")))

        # 2) If user adds a file in an outer created directory, only empty inner dirs are removed.
        box2 = self.make_box("cfg-created-dirs-keep", [comp])
        rc, out = box2.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup2 = box2.latest_backup()
        keep = box2.path(".config", "keep.txt")
        write(keep, "user file\n")

        rc, out = box2.run("restore", "--backup", backup2)
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(box2.path(".config", "demo", "sub", "rc")))
        self.assertFalse(os.path.exists(box2.path(".config", "demo", "sub")))
        self.assertFalse(os.path.exists(box2.path(".config", "demo")))
        self.assertTrue(os.path.isdir(box2.path(".config")))
        self.assertEqual(read(keep), "user file\n")

    def test_dir_fd_write_unlink_and_cleanup_stay_bound_after_parent_swap(self):
        box = self.make_box("dirfd-bound", [DEMO_SKILL])
        real_dir = Path(box.path(".agents", "skills", "demo-skill"))
        real_dir.mkdir(parents=True)
        moved_dir = Path(box.path(".agents", "skills", "demo-skill-moved"))
        external = self.root / "external-dirfd"
        external.mkdir()
        write(str(external / "SKILL.md"), "external must stay untouched\n")
        victim = self.root / "external-leaf-victim.md"
        write(str(victim), "victim untouched\n")

        with mock.patch.dict(os.environ, {"HOME": box.home}):
            env = load_sandbox_env(box)
            with env.open_safe_dir(str(real_dir), create=False) as (dir_fd, _):
                # Swap the path to an external symlink AFTER the parent dir_fd was opened.
                os.rename(str(real_dir), str(moved_dir))
                os.symlink(str(external), str(real_dir))

                # Write stays bound to the validated directory inode (moved_dir), never external.
                env.atomic_write_in_dir(dir_fd, "SKILL.md", b"bound write\n")
                self.assertEqual(read(str(moved_dir / "SKILL.md")), "bound write\n")
                self.assertEqual(read(str(external / "SKILL.md")), "external must stay untouched\n")

                # Failed write cleans up temp file in dir_fd without touching external or victim.
                os.symlink(str(victim), str(moved_dir / "leaf.md"))
                with self.assertRaises(RuntimeError):
                    env.atomic_write_in_dir(dir_fd, "leaf.md", b"overwrite\n", allow_replace_symlink=False)
                self.assertEqual(read(str(victim)), "victim untouched\n")
                self.assertEqual([n for n in os.listdir(str(moved_dir)) if n.startswith(".aiwb-")], [])
                self.assertEqual([n for n in os.listdir(str(external)) if n.startswith(".aiwb-")], [])

                # Unlink via dir_fd removes from moved_dir, never external.
                env.safe_unlink_in_dir(dir_fd, "SKILL.md")
                self.assertFalse((moved_dir / "SKILL.md").exists())
                self.assertEqual(read(str(external / "SKILL.md")), "external must stay untouched\n")

    def test_restore_rejects_corrupt_backup_before_overwriting_target(self):
        box = self.make_box("corrupt-backup", [DEMO_SKILL])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        write(os.path.join(box.repo, "skills", "demo-skill", "SKILL.md"), SKILL_BODY + "第二版。\n")
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup = box.latest_backup()

        target = box.path(".agents", "skills", "demo-skill", "SKILL.md")
        v2_text = read(target)
        v2_state = dict(box.state()["components"]["demo-skill:shared"])

        backup_dir = Path(box.path(".ai-workbench", "environment", "backups", backup))
        manifest = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
        entry = next(e for e in manifest["entries"] if e["component"] == "demo-skill:shared")
        (backup_dir / entry["backup_file"]).write_text("CORRUPTED BACKUP BYTES\n", encoding="utf-8")

        for argv in (
            ("restore", "--backup", backup, "--dry-run"),
            ("restore", "--backup", backup),
            ("restore", "--backup", backup, "--force"),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("不一致", out)
            self.assertNotIn("将执行", out, argv)
            self.assertEqual(read(target), v2_text, argv)
            self.assertEqual(box.state()["components"]["demo-skill:shared"], v2_state, argv)

    def test_restore_returns_nonzero_when_backup_file_missing(self):
        cfg_comp = {
            "id": "demo-policy-block",
            "type": "config_block",
            "path": "~/.bashrc",
            "why": "distinguish policy skip from restore failure",
            "body": ["export POLICY_SKIP_TEST=1"],
        }
        box = self.make_box("missing-backup", [DEMO_SKILL, cfg_comp])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        write(os.path.join(box.repo, "skills", "demo-skill", "SKILL.md"), SKILL_BODY + "第二版。\n")
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup = box.latest_backup()

        target = box.path(".agents", "skills", "demo-skill", "SKILL.md")
        v2_text = read(target)
        v2_state = dict(box.state()["components"]["demo-skill:shared"])
        backup_dir = Path(box.path(".ai-workbench", "environment", "backups", backup))
        manifest = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
        entry = next(e for e in manifest["entries"] if e["component"] == "demo-skill:shared")
        (backup_dir / entry["backup_file"]).unlink()

        for argv in (
            ("restore", "--backup", backup, "--dry-run"),
            ("restore", "--backup", backup),
        ):
            rc, out = box.run(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("失败", out)
            self.assertNotIn("将执行", out, argv)
            self.assertEqual(read(target), v2_text, argv)
            self.assertEqual(box.state()["components"]["demo-skill:shared"], v2_state, argv)

        # Verify policy-based skip (edited config_block without --force) still exits 0.
        box2 = self.make_box("policy-skip-ok", [cfg_comp])
        rc, out = box2.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup2 = box2.latest_backup()
        bashrc = box2.path(".bashrc")
        write(bashrc, read(bashrc).replace("POLICY_SKIP_TEST=1", "POLICY_SKIP_TEST=2"))
        rc, out = box2.run("restore", "--backup", backup2)
        self.assertEqual(rc, 0, out)
        self.assertIn("跳过", out)
        self.assertIn("POLICY_SKIP_TEST=2", read(bashrc))

    def test_claude_confirm_register_passes_opened_dir_fd_to_settings_write(self):
        source = HERE.parents[1] / "claude-confirm" / "confirm.py"
        comp = {
            "id": "claude-confirm",
            "type": "claude_confirm",
            "opt_in": True,
            "source": "tools/claude-confirm/confirm.py",
            "path": "~/.local/share/ai-workbench/hooks/claude-confirm.py",
            "settings": "~/.claude/settings.json",
        }
        box = self.make_box("claude-dirfd", [comp], clients={"claude": {"hook_files": ["~/.claude/settings.json"]}})
        copied = Path(box.repo) / "tools/claude-confirm/confirm.py"
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copied)

        claude_dir = Path(box.path(".claude"))
        moved_orig = Path(box.path(".claude-orig"))
        decoy_dir = Path(box.path(".claude-decoy"))
        decoy_dir.mkdir()

        seen_dir_fds = []
        with mock.patch.dict(os.environ, {"HOME": box.home}):
            env = load_sandbox_env(box)
            env.STATE_DIR = os.path.join(box.home, ".ai-workbench", "environment")
            env.BACKUP_ROOT = os.path.join(env.STATE_DIR, "backups")
            env.STATE_PATH = os.path.join(env.STATE_DIR, "state.json")
            orig_write = env.write_claude_settings
            orig_save = env.Backup.save

            def save_and_swap(self_backup, path, *args, **kwargs):
                entry = orig_save(self_backup, path, *args, **kwargs)
                if kwargs.get("kind") == "json_hook" and claude_dir.exists() and not moved_orig.exists():
                    # Swap ~/.claude to another real directory after open_safe_dir opened it.
                    os.rename(str(claude_dir), str(moved_orig))
                    os.rename(str(decoy_dir), str(claude_dir))
                return entry

            def wrapped_write(path, data, expected_raw, dir_fd=None):
                seen_dir_fds.append(dir_fd)
                return orig_write(path, data, expected_raw, dir_fd=dir_fd)

            with mock.patch.object(env.Backup, "save", save_and_swap), \
                 mock.patch.object(env, "write_claude_settings", side_effect=wrapped_write), \
                 contextlib.redirect_stdout(io.StringIO()):
                rc = env.main(["apply", "--profile", "harness", "--only", "claude-confirm"])

        self.assertEqual(rc, 0)
        self.assertEqual(len(seen_dir_fds), 1)
        self.assertIsNotNone(seen_dir_fds[0])
        # Registration stayed bound to the original opened dir_fd (moved_orig), never writing into the swapped dir.
        self.assertTrue((moved_orig / "settings.json").is_file())
        self.assertFalse((claude_dir / "settings.json").exists())

    def test_new_files_respect_caller_umask_and_overwrite_preserves_existing_mode(self):
        cfg_comp = {
            "id": "demo-umask-block",
            "type": "config_block",
            "path": "~/.config/demo/rc",
            "why": "umask test",
            "body": ["export UMASK_TEST=1"],
        }
        box = self.make_box("umask-077", [skill_with_companion(), cfg_comp])

        def run_with_umask(mask, *argv):
            env = dict(os.environ)
            env["HOME"] = box.home
            env["XDG_CONFIG_HOME"] = os.path.join(box.home, ".config")
            env["XDG_DATA_HOME"] = os.path.join(box.home, ".local", "share")
            env["XDG_STATE_HOME"] = os.path.join(box.home, ".local", "state")
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            script = (
                "import os, runpy, sys; "
                "os.umask(int(sys.argv[1], 8)); "
                "target = sys.argv[2]; "
                "sys.argv = [target] + sys.argv[3:]; "
                "runpy.run_path(target, run_name='__main__')"
            )
            proc = subprocess.run(
                [sys.executable, "-c", script, "%03o" % mask, os.path.join(box.env_dir, "env.py"), *argv],
                cwd=box.repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            return proc.returncode, proc.stdout

        rc, out = run_with_umask(0o077, "apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        for path in (
            box.path(".agents", "skills", "demo-skill", "SKILL.md"),
            box.path(".agents", "skills", "demo-skill", "agents", "openai.yaml"),
            box.path(".config", "demo", "rc"),
            box.path(".ai-workbench", "environment", "state.json"),
        ):
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600, path)

        # Overwriting an existing file preserves its current mode even under umask 077.
        skill_md = box.path(".agents", "skills", "demo-skill", "SKILL.md")
        os.chmod(skill_md, 0o640)
        write(os.path.join(box.repo, "skills", "demo-skill", "SKILL.md"), SKILL_BODY + "第二版。\n")
        rc, out = run_with_umask(0o077, "apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        self.assertEqual(stat.S_IMODE(os.stat(skill_md).st_mode), 0o640)

    def test_stale_copy_with_empty_subdirs_is_fully_removed_and_check_passes(self):
        # Case 1: stale copy contains only nested empty subdirectories (0 files).
        box = self.make_box("stale-empty-only", [skill_with_companion(stale=["~/.codex/skills/demo-skill"])])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        stale_dir = Path(box.path(".codex", "skills", "demo-skill"))
        (stale_dir / "empty" / "nested").mkdir(parents=True)

        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        self.assertFalse(stale_dir.exists(), out)
        rc, out = box.run("check", "--profile", "harness")
        self.assertEqual(rc, 0, out)

        # Case 2: stale copy contains a matching file AND an empty sibling subdirectory.
        (stale_dir / "empty_sibling").mkdir(parents=True)
        shutil.copy2(box.path(".agents", "skills", "demo-skill", "SKILL.md"), str(stale_dir / "SKILL.md"))
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        self.assertFalse(stale_dir.exists(), out)
        rc, out = box.run("check", "--profile", "harness")
        self.assertEqual(rc, 0, out)

    def test_restore_rejects_missing_empty_or_malformed_backup_sha256(self):
        box = self.make_box("invalid-backup-sha", [DEMO_SKILL])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        write(os.path.join(box.repo, "skills", "demo-skill", "SKILL.md"), SKILL_BODY + "第二版。\n")
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup = box.latest_backup()

        target = box.path(".agents", "skills", "demo-skill", "SKILL.md")
        v2_text = read(target)
        v2_state = dict(box.state()["components"]["demo-skill:shared"])

        backup_dir = Path(box.path(".ai-workbench", "environment", "backups", backup))
        manifest_path = backup_dir / "manifest.json"
        original_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entry_orig = next(e for e in original_manifest["entries"] if e["component"] == "demo-skill:shared")
        (backup_dir / entry_orig["backup_file"]).write_text("CORRUPTED BACKUP\n", encoding="utf-8")

        for label, bad_sha in (
            ("missing", ...),
            ("none", None),
            ("empty", ""),
            ("short", "deadbeef"),
            ("nonhex", "z" * 64),
            ("int", 12345),
        ):
            manifest = json.loads(json.dumps(original_manifest))
            entry = next(e for e in manifest["entries"] if e["component"] == "demo-skill:shared")
            if bad_sha is ...:
                entry.pop("sha256", None)
            else:
                entry["sha256"] = bad_sha
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            for argv in (
                ("restore", "--backup", backup, "--dry-run"),
                ("restore", "--backup", backup),
                ("restore", "--backup", backup, "--force"),
            ):
                rc, out = box.run(*argv)
                self.assertEqual(rc, 1, (label, argv, out))
                self.assertIn("缺少有效的 sha256", out, (label, argv, out))
                self.assertNotIn("将执行", out, (label, argv, out))
                self.assertEqual(read(target), v2_text, (label, argv))
                self.assertEqual(box.state()["components"]["demo-skill:shared"], v2_state, (label, argv))

    def test_restore_non_utf8_config_block_preserves_prior_skill_rollback_state(self):
        after_block = {
            "id": "demo-after-block",
            "type": "config_block",
            "path": "~/.config/demo/after.rc",
            "why": "verify restore continues after non-utf8 config failure",
            "body": ["export AFTER_OK=1"],
        }
        nonutf8_block = {
            "id": "demo-nonutf8-block",
            "type": "config_block",
            "path": "~/.bashrc",
            "why": "existing config becomes non-utf8 before restore",
            "body": ["export NONUTF8_TEST=1"],
        }
        # Order in apply: after_block -> nonutf8_block -> DEMO_SKILL.
        # Reverse order in restore: DEMO_SKILL (ok) -> nonutf8_block (fail) -> after_block (ok).
        box = self.make_box("restore-nonutf8-batch", [after_block, nonutf8_block, DEMO_SKILL])
        rc, out = box.run("apply", "--profile", "harness")
        self.assertEqual(rc, 0, out)
        backup = box.latest_backup()

        bashrc = Path(box.path(".bashrc"))
        raw_bad = b"export BAD=1\n\xff\xfe\x00\n"
        bashrc.write_bytes(raw_bad)

        rc, out = box.run("restore", "--backup", backup)
        self.assertEqual(rc, 1, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("失败", out)

        # Skill rolled back before the decode error AND its state entries were removed.
        self.assertFalse(os.path.exists(box.path(".agents", "skills", "demo-skill", "SKILL.md")))
        self.assertFalse(os.path.lexists(box.path(".claude", "skills", "demo-skill")))
        state_components = box.state()["components"]
        self.assertNotIn("demo-skill:shared", state_components)
        self.assertNotIn("demo-skill:shared-link", state_components)

        # Subsequent entry after the decode error was also restored and removed from state.
        self.assertFalse(os.path.exists(box.path(".config", "demo", "after.rc")))
        self.assertNotIn("demo-after-block", state_components)

        # Non-UTF-8 file stayed untouched and its state entry remained recorded.
        self.assertEqual(bashrc.read_bytes(), raw_bad)
        self.assertIn("demo-nonutf8-block", state_components)


if __name__ == "__main__":
    unittest.main()
