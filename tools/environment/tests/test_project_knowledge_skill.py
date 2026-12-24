"""Offline examples of Skill output. No model, client installation or shared writes."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SAMPLE = HERE / "knowledge_sample"
READER = HERE.parent / "project_knowledge.py"
SKILL = HERE.parents[2] / "skills/project-knowledge/SKILL.md"


class Draft(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = shutil.copytree(SAMPLE / "legacy", self.root / "catalog")
        self.env = dict(HOME=str(self.root), PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1")
        self.guide = self.repo / "guide.md"
        self.index = json.loads((SAMPLE / "index.json").read_text())

    def command(self, *args, rc=0):
        outcome = subprocess.run(args, cwd=self.repo, env=self.env, capture_output=True,
                                 text=True, timeout=15)
        self.assertEqual(outcome.returncode, rc, outcome.stderr + outcome.stdout)
        return outcome

    def cli(self, action, *args, rc=0):
        return json.loads(self.command(sys.executable, "-B", READER, action,
                                       "--repo", self.repo, *args, rc=rc).stdout)

    def declare(self):
        folder = self.repo / ".aiwb"
        folder.mkdir()
        (folder / "project-context.json").write_text(json.dumps(self.index))

    def accepted(self):
        for name in ("guide.md", "pilot.md"):
            shutil.copyfile(SAMPLE / name, self.repo / name)
        self.declare()

    def snapshot(self):
        return {path.relative_to(self.repo): path.read_bytes()
                for path in self.repo.rglob("*") if path.is_file()}

    def revisions(self):
        response = self.cli("discover")
        self.assertEqual(response["status"], "ok", response)
        return {row["id"]: row["revision"] for row in response["items"]}

    def read_check(self, source, key, revision, evidence, reusable):
        target = ("--source", source, "--id", key, "--revision", revision)
        read = self.cli("read", *target)
        self.assertTrue(read["complete"], read)
        checked = self.cli("check", *target, "--entrypoint", "request", "--environment", "test",
                           "--evidence", json.dumps(evidence))
        self.assertEqual(checked["reusable"], reusable, checked)
        return read["content"]

    def test_first_draft_with_no_phase(self):
        # Fill the shipped template with observations from the old project.
        before = self.snapshot()
        self.assertEqual(self.cli("discover")["status"], "not_configured")
        template = SKILL.read_text().split("```markdown\n")[1].split("```")[0]
        values = iter(["failures", "request records one failure and maps it for display.",
                       "Local synchronous reads", "test", "boundary", "request",
                       "ADR.md\ncatalog.py\ntest_catalog.py", "Boundary changes",
                       "Background jobs", "failures"])
        block = re.sub(r"<[^!<>\n]+>", lambda _: next(values), template)
        self.assertEqual(before, self.snapshot())
        # Mount only the reviewed DESIGN draft. No evidence for a product phase.
        (self.repo / "DESIGN.md").write_text(block)
        source = self.index["knowledgeSources"][0]
        source.update(ref="DESIGN.md", entries=[source["entries"][1]])
        self.declare()
        mounted = self.snapshot()
        self.assertEqual(set(mounted) - set(before), {Path("DESIGN.md"), Path(".aiwb/project-context.json")})
        self.assertIn("PRODUCT", self.cli("discover")["unknown"])
        content = self.read_check("DESIGN.md", "failures", self.revisions()["failures"],
                                  {"boundary": "request"}, False)
        self.assertEqual(content["Evidence"], ["ADR.md", "catalog.py", "test_catalog.py"])
        self.assertEqual(self.snapshot(), mounted)

    def test_confirmed_draft_and_slogan_control(self):
        self.accepted()
        original = self.snapshot()
        revisions = self.revisions()
        self.assertEqual(set(revisions), {"pilot", "failures", "access"})
        for key, evidence, files in (
                ("pilot", {"stage": "pilot"}, ["pilot.md", "ADR.md"]),
                ("failures", {"boundary": "request"}, ["ADR.md", "catalog.py", "test_catalog.py"]),
                ("access", {"entry": "request"}, ["ADR.md", "catalog.py", "test_catalog.py"])):
            content = self.read_check("guide.md", key, revisions[key], evidence, True)
            self.assertEqual(content["Evidence"], files)
            self.assertEqual(content["Preconditions"], dict(evidence, environment="test"))
        self.assertEqual(self.snapshot(), original)
        shutil.copyfile(SAMPLE / "slogans.md", self.guide)
        for key in revisions:
            result = self.cli("read", "--source", "guide.md", "--id", key, rc=1)
            self.assertEqual(result["status"], "incomplete")
            self.assertFalse(result["complete"])

    def test_scoped_recheck_and_stage_change(self):
        self.accepted()
        old = self.revisions()
        # An unverified identity path must not invalidate prior, unrelated decisions.
        self.read_check("guide.md", "access", old["access"], {}, False)
        self.read_check("guide.md", "access", old["access"], {"entry": "direct"}, False)
        self.assertEqual(self.revisions(), old)
        # Simulate an owner's annotation and a revised decision in the same chapter.
        self.guide.write_text("Author's note\n" + self.guide.read_text())
        before = self.snapshot()
        with (self.repo / "pilot.md").open("a") as stream:
            stream.write("第二个用例已确认，扩展阶段支持按需选择查询模式。\n")
        updated = self.guide.read_text().replace('"stage":"pilot"', '"stage":"expanded"')
        updated = updated.replace("首批读者先验证按编号查看一个收藏标题。固定默认值，暂缓配置化和批量查询",
                                  "读者可按需选择查询模式，暂缓批量查询")
        updated = updated.replace("本地试点首版同步查询", "本地扩展阶段同步查询")
        self.guide.write_text(updated.replace("出现第二个明确用例", "新增查询模式"))
        new = self.revisions()
        self.assertEqual([key for key in new if new[key] != old[key]], ["pilot"])
        self.assertTrue(self.guide.read_text().startswith("Author's note\n"))
        self.assertEqual(self.cli("read", "--source", "guide.md", "--id", "pilot",
                                  "--revision", old["pilot"], rc=1)["status"], "revision_changed")
        content = self.read_check("guide.md", "pilot", new["pilot"], {"stage": "expanded"}, True)
        self.assertEqual(content["Evidence"], ["pilot.md", "ADR.md"])
        after = self.snapshot()
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual({p.name for p in before if before[p] != after[p]}, {"guide.md", "pilot.md"})

    def test_review_patch_exposes_three_independent_regressions(self):
        self.command(sys.executable, "-B", "-m", "unittest")
        self.command("git", "apply", SAMPLE / "review.diff")
        result = self.command(sys.executable, "-B", "-m", "unittest", rc=1)
        self.assertEqual(set(re.findall("^FAIL: (test_\\w+)", result.stderr, re.M)),
                         {"test_invalid_session", "test_other_account", "test_store_failure"})
        self.assertIn("FAILED (failures=3)", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
