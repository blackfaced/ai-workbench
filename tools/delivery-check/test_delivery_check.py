#!/usr/bin/env python3
"""Offline CLI probes with two temporary repositories and no native messages."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).with_name("delivery_check.py")
PRODUCER = "example/producer"
CONSUMER = "example/consumer"
SENDER = "cf839224-b373-4296-a7a8-c77e425e2ea7"
RECIPIENT = "922bd86a-9cbc-4573-b3f4-eb22dae3fb5b"
MESSAGE = "ec44768d-08ca-4949-bdd6-f9ae31172e47"


class PlanDecisions(unittest.TestCase):
    def test_reuse_only_matching_decisions_never_reuses_read_authority(self):
        from delivery_check import pending_decisions, read_handoff
        identity = dict(repository="example/service", task_id="task-a")
        approved = dict(identity, decisions={"goal": "export-v1", "tests": "local"})
        current = json.loads(json.dumps(approved))
        self.assertEqual(pending_decisions(current=current, confirmed=approved), [])
        current["decisions"]["tests"] = "integration"
        self.assertEqual(pending_decisions(current=current, confirmed=approved), ["tests"])
        self.assertEqual(pending_decisions(current=current, confirmed=current), [])
        scope = dict(identity, target="A", contract="integration")
        result = read_handoff(current=scope, confirmed=scope, grant=None,
                              lookup=lambda _: self.fail("unauthorized read"))
        self.assertEqual(result["status"], "verify_read_authority")
        for old in (None, dict(approved, task_id="other"), dict(approved, repository="example/other")):
            self.assertEqual(pending_decisions(current=current, confirmed=old), ["goal", "tests"])
        old = dict(current, decisions=dict(current["decisions"], publish="tickets"))
        self.assertEqual(pending_decisions(current=current, confirmed=old), ["publish"])
        for missing in ({}, {"goal": "export-v1"}, {"goal": "", "tests": "local"}):
            with self.assertRaises(ValueError):
                pending_decisions(current=dict(current, decisions=missing), confirmed=approved)


class ReadRecovery(unittest.TestCase):
    def test_recheck_registered_reader_and_continue_unrestricted_work(self):
        from delivery_check import read_handoff
        scope = dict(task_id="task-a", repository="example/service", target="A", contract="revision-1")
        grant = dict(scope=scope, role="reader", reference="a1", access="read")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").write_text("A")
            (root / "registry").write_text('{"A":["reader","a1"],"B":["reader","b1"]}')
            (root / "default").write_text("503")
            (root / "a1").write_text('{"status":"healthy","legacy":"ok"}')
            (root / "public").write_text("available")
            opened = []

            def read(name):
                opened.append(name)
                return (root / name).read_text()

            def lookup(target):
                return json.loads(read("registry"))[target]

            self.assertEqual(read("default"), "503")
            target = read("config")
            result = read_handoff(current=dict(scope, target=target), confirmed=scope,
                                  grant=grant, lookup=lookup)
            self.assertEqual(result["plan"], "reuse")
            self.assertEqual(result["status"], "matched")
            value = json.loads(read(result["reference"]))
            self.assertEqual(value["legacy"], "ok")
            self.assertEqual(opened, ["default", "config", "registry", "a1"])
            self.assertEqual(value["status"], "healthy")
            self.assertEqual(result["role"], "reader")

            for change in (None, dict(grant, paused=True), dict(grant, access="fixed"),
                           dict(grant, scope=dict(scope, task_id="old"))):
                opened.clear()
                limited = read_handoff(current=scope, confirmed=scope, grant=change, lookup=lookup)
                self.assertEqual(limited, {"plan": "reuse", "status": "verify_read_authority", "target": "A"})
                self.assertEqual(read("public"), "available")
                self.assertEqual(opened, ["public"])
            for key in scope:
                changed = read_handoff(current=dict(scope, **{key: "other"}), confirmed=scope,
                                       grant=grant, lookup=lookup)
                self.assertEqual(changed["plan"], "reconfirm")
                self.assertNotIn("reference", changed)
            self.assertEqual(opened, ["public"])
            for other in (dict(grant, reference="b1"), dict(grant, role="owner")):
                mismatch = read_handoff(current=scope, confirmed=scope, grant=other, lookup=lookup)
                self.assertEqual(mismatch["status"], "verify_registration")
                self.assertNotIn("reference", mismatch)
            (root / "registry").unlink()
            self.assertEqual(read_handoff(current=scope, confirmed=scope, grant=grant,
                                          lookup=lookup)["status"], "registration_unavailable")


class DeliveryCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        home = self.root / "home"
        home.mkdir()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.repos = {}
        for repository in (PRODUCER, CONSUMER):
            cwd = self.root / repository.split("/")[-1]
            cwd.mkdir()
            self.repos[repository] = cwd
            self.git(repository, "init", "-q")
            self.git(repository, "remote", "add", "origin", f"https://github.com/{repository}.git")
        self.write(PRODUCER, "export.json", '{"original": "ok"}')
        self.write(PRODUCER, "fixture.txt", "fixture")
        self.write(PRODUCER, "exported.py", 'import json\nassert "ok" in json.load(open("export.json")).values()')
        self.write(PRODUCER, "unrelated.py", "assert 2 + 2 == 4")
        self.write(CONSUMER, ".gitignore", "fixture-local.txt\nreceived.json\n")
        self.write(CONSUMER, "effect.txt", "")
        self.write(CONSUMER, "input-version.txt", "original")
        self.write(CONSUMER, "received.json", '{"original": "ok"}')
        self.write(CONSUMER, "imported.py", 'import json\nassert json.load(open("received.json"))["original"] == "ok"')
        self.write(CONSUMER, "integration.py", 'import runpy\nrunpy.run_path("imported.py")')
        for repository in self.repos:
            self.commit(repository)
        self.record = {
            "schema_version": 1,
            "run_id": "example-run",
            "task_id": "c5d9585c-dd2f-4ec4-8c92-3fea927f7903",
            "project": {
                "repository": CONSUMER,
                "issue_url": f"https://github.com/{CONSUMER}/issues/42",
                "issue_body_sha256": hashlib.sha256(b"public synthetic issue").hexdigest(),
            },
            "repositories": {name: str(cwd) for name, cwd in self.repos.items()},
            "checks": {
                "exported": self.check(PRODUCER, "exported.py", fixtures=["fixture.txt", "export.json"]),
                "unrelated": self.check(PRODUCER, "unrelated.py",
                                        input_closure={"complete": True, "paths": []}),
                "imported": self.check(
                    CONSUMER, "imported.py", requires=["exported"],
                    consumes=[{"repository": PRODUCER, "export": "export.json", "input": "received.json"}],
                ),
                "integration": self.check(CONSUMER, "integration.py", final=True),
            },
            "results": [],
        }

    def check(self, repository, test, **extra):
        return {"repository": repository, "test": test, "fixtures": [],
                "command": [sys.executable, "-B", test], "runtime": sys.version.split()[0],
                "requires": [], "consumes": [], "final": False, **extra}

    def write(self, repository, path, content):
        (self.repos[repository] / path).write_text(content, encoding="utf-8")

    def git(self, repository, *args):
        return subprocess.check_output(
            ["git", "-c", "core.hooksPath=/dev/null", "-C", str(self.repos[repository]), *args],
            env=self.env, text=True, stderr=subprocess.PIPE,
        ).strip()

    def commit(self, repository):
        self.git(repository, "add", ".")
        self.git(repository, "-c", "user.name=Fixture", "-c",
                 "user.email=fixture@example.invalid", "commit", "-qm", "fixture")

    def observe(self, *args):
        record = self.root / "record.json"
        record.write_text(json.dumps(self.record), encoding="utf-8")
        output = subprocess.check_output(
            [sys.executable, "-B", str(CLI), "--record", str(record), *args],
            cwd=self.root, env=self.env,
        )
        return json.loads(output)

    def execute(self, check_id, observation, assertion=None):
        check = self.record["checks"][check_id]
        observed = observation["checks"][check_id]
        self.assertTrue(observed["snapshot"], observed)
        cwd = self.repos[check["repository"]]
        run = subprocess.run(check["command"], cwd=cwd, env=self.env, capture_output=True, text=True)
        after = self.observe()["checks"][check_id]
        self.assertEqual(after["snapshot"], observed["snapshot"])
        evidence = self.root / f"{check_id}-{len(self.record['results'])}.log"
        evidence.write_text(run.stdout + run.stderr, encoding="utf-8")
        if assertion:
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(assertion, run.stderr)
        else:
            self.assertEqual(run.returncode, 0, run.stderr)
        self.record["results"].append(
            {"check": check_id, "attempt_id": evidence.stem,
             "snapshot": observed["snapshot"], "status": "fail" if run.returncode else "pass",
             "assertion": assertion, "evidence_refs": [str(evidence)]}
        )

    def test_review_uses_merge_base_for_diverged_branch(self):
        root = self.repos[PRODUCER]
        fork = self.git(PRODUCER, "rev-parse", "HEAD")
        self.git(PRODUCER, "checkout", "-qb", "proposal")
        self.write(PRODUCER, "committed.txt", "candidate")
        self.commit(PRODUCER)
        self.git(PRODUCER, "checkout", "-qb", "base-update", fork)
        self.write(PRODUCER, "unrelated.txt", "upstream")
        self.commit(PRODUCER)
        base = self.git(PRODUCER, "rev-parse", "HEAD")
        self.git(PRODUCER, "checkout", "-q", "proposal")
        output = subprocess.check_output(
            [sys.executable, "-B", str(CLI.with_name("review_candidate.py")),
             "--repository", PRODUCER, "--root", str(root), "--base", base, "--mode", "branch"],
            env=self.env, cwd=self.root)
        result = json.loads(output)
        self.assertEqual(result["committed"]["paths"], ["committed.txt"])
        self.assertEqual(result["base"], base)
        self.assertEqual(result["merge_base"], fork)
        self.assertEqual(result["status"], "observed")

    def test_review_new_file_only_never_uses_empty_head_as_the_candidate(self):
        base = self.git(PRODUCER, "rev-parse", "HEAD")
        path = "new rules.md"
        self.write(PRODUCER, path, "first")
        self.assertEqual(self.git(PRODUCER, "diff", base + "...HEAD"), "")
        # Exercise the invocation shipped to the reviewer, never shell-evaluate Markdown.
        skill = CLI.parents[2] / "skills/deliver-spec/SKILL.md"
        commands = [shlex.split(line) for line in skill.read_text().splitlines()
                    if line.startswith("python3 -B ") and "review_candidate.py" in line]
        self.assertEqual(len(commands), 1)
        template = commands[0]
        self.assertEqual(template, ["python3", "-B", "$AIWB_ROOT/tools/delivery-check/review_candidate.py",
                                    "--repository", "$repo", "--root", "$checkout", "--base", "$base",
                                    "--mode", "worktree"])
        values = {"python3": sys.executable, template[2]: str(CLI.with_name("review_candidate.py")),
                  "$repo": PRODUCER, "$checkout": str(self.repos[PRODUCER]), "$base": base}
        worktree = [values.get(arg, arg) for arg in template]
        cli = worktree[:-1]
        fixed = json.loads(subprocess.check_output(cli + ["fixed", "--commit", base], env=self.env))
        self.assertEqual(fixed["status"], "empty")
        review = json.loads(subprocess.check_output(worktree, env=self.env))
        self.assertEqual(review["status"], "observed")
        self.assertEqual(review["untracked"][path]["sha256"], hashlib.sha256(b"first").hexdigest())
        self.assertNotEqual(review["digest"], fixed["digest"])
        self.write(PRODUCER, path, "other")
        check = subprocess.run(worktree + ["--expect", review["digest"]], env=self.env, capture_output=True)
        self.assertEqual(check.returncode, 2)
        self.assertEqual(json.loads(check.stdout)["reason"], "candidate_changed")
        self.assertEqual(self.git(PRODUCER, "rev-parse", "HEAD"), base)
        self.assertEqual(self.git(PRODUCER, "diff", "--cached", "--name-only"), "")

    def test_review_current_worktree_distinguishes_all_layers(self):
        base = self.git(PRODUCER, "rev-parse", "HEAD")

        def review(mode, *extra, code=0):
            proc = subprocess.run(
                [sys.executable, "-B", str(CLI.with_name("review_candidate.py")),
                 "--repository", PRODUCER, "--root", str(self.repos[PRODUCER]),
                 "--base", base, "--mode", mode, *extra],
                env=self.env, cwd=self.root, capture_output=True)
            self.assertEqual(proc.returncode, code, proc.stderr)
            return json.loads(proc.stdout)

        branch = review("branch")
        self.assertEqual(branch["committed"]["paths"], [])
        self.assertEqual(branch["status"], "empty")
        self.write(PRODUCER, "fixture.txt", "staged")
        self.git(PRODUCER, "add", "fixture.txt")
        self.write(PRODUCER, "fixture.txt", "unstaged")
        self.write(PRODUCER, "new file.py", "version one")
        self.assertIn("worktree", review("branch", code=2)["reason"])
        fixed = review("fixed", "--commit", base)
        self.assertNotEqual(branch["digest"], fixed["digest"])
        current = review("worktree")
        self.assertEqual(current["status"], "observed")
        self.assertEqual(current["committed"]["paths"], [])
        for key in ("staged", "unstaged"):
            self.assertEqual(current[key]["paths"], ["fixture.txt"])
        self.assertEqual(list(current["untracked"]), ["new file.py"])
        self.assertEqual(review("worktree", "--expect", current["digest"]), current)
        for name, content in (("new file.py", "version two"), ("fixture.txt", "repair")):
            self.write(PRODUCER, name, content)
            self.assertEqual(review("worktree", "--expect", current["digest"], code=2)["reason"],
                             "candidate_changed")
            current = review("worktree")
        self.assertEqual(self.git(PRODUCER, "rev-parse", "HEAD"), base)
        self.assertEqual(self.git(PRODUCER, "show", ":fixture.txt"), "staged")
        self.commit(PRODUCER)
        self.assertEqual(review("fixed", "--commit", base), fixed)
        self.assertEqual(review("branch")["committed"]["paths"], ["fixture.txt", "new file.py"])
        self.assertEqual(review("fixed", "--commit", "HEAD", code=2)["status"], "error")

    def test_independent_check_binds_distinct_people_and_actual_observation(self):
        check = self.record["checks"]["exported"]
        self.record["checks"] = {"exported": check}
        check.update(final=True, independent_qa={"author": "builder", "designer": "planner", "executor": "tester",
                                                "expected": "ok"})
        self.execute("exported", self.observe())
        row = self.record["results"][0]
        self.assertEqual(self.observe()["status"], "pending")
        value = json.loads((self.repos[PRODUCER] / "export.json").read_text())["original"]
        row.update(executor="tester", transport_status="completed", observation=value)
        self.assertEqual(self.observe()["status"], "checks_passed")
        for change in (dict(executor="planner"), dict(executor="builder"), dict(executor="unknown"),
                       dict(executor=" Planner "), dict(executor=None), dict(observation=None),
                       dict(transport_status="timeout"), dict(observation="wrong")):
            with self.subTest(change=change):
                self.record["results"] = [dict(row, **change)]
                result = self.observe()
                self.assertEqual(result["status"], "pending")
                self.assertEqual(result["rerun"], ["exported"])
        self.record["results"] = [dict(row, evidence_refs=[])]
        with self.assertRaises(subprocess.CalledProcessError):
            self.observe()
        for field, identity in (("designer", " Tester "), ("author", "tester"), ("designer", "unknown")):
            policy = check["independent_qa"]
            original = policy[field]
            policy[field] = identity
            self.record["results"] = []
            self.execute("exported", self.observe())
            self.record["results"][0].update(executor="tester", transport_status="completed", observation=value)
            self.assertEqual(self.observe()["checks"]["exported"]["reason"], "independent_evidence_unverified")
            policy[field] = original

    def test_affected_checks_retain_unrelated_evidence_and_require_final_integration(self):
        # First establish a passing old candidate, including final integration.
        for check_id in ("exported", "unrelated", "imported", "integration"):
            self.execute(check_id, self.observe())
        self.assertEqual(self.observe()["status"], "checks_passed")

        exported = '{"replacement": "ok"}'
        self.write(PRODUCER, "export.json", exported)
        self.commit(PRODUCER)
        renamed = self.observe()
        self.assertEqual(renamed["checks"]["unrelated"]["attempt_id"], "unrelated-1")
        self.assertEqual(renamed["rerun"], ["exported", "imported", "integration"])
        self.write(CONSUMER, "received.json", exported)
        self.write(CONSUMER, "input-version.txt", "replacement")
        self.commit(CONSUMER)
        self.execute("exported", self.observe())
        self.execute("imported", self.observe(), "KeyError: 'original'")
        failed = self.observe()
        self.assertEqual(failed["checks"]["exported"]["status"], "pass")
        self.assertEqual(failed["checks"]["imported"]["status"], "fail")
        self.assertEqual(failed["checks"]["integration"]["status"], "pending")
        self.assertEqual(failed["rerun"], ["imported", "integration"])

        self.write(CONSUMER, "imported.py", 'import json\nassert json.load(open("received.json"))["replacement"] == "ok"')
        self.commit(CONSUMER)
        repaired = self.observe()
        self.assertEqual(repaired["checks"]["unrelated"]["attempt_id"], "unrelated-1")
        self.assertEqual(repaired["checks"]["imported"]["status"], "pending")
        self.assertEqual(repaired["rerun"], ["imported", "integration"])
        self.execute("imported", repaired)
        self.assertEqual(self.observe()["rerun"], ["integration"])
        self.execute("integration", self.observe())
        self.assertEqual(self.observe()["status"], "checks_passed")
        self.assertEqual(self.record["results"][5]["status"], "fail")

    def test_hidden_tracked_source_blocks_consumer_and_final_only(self):
        self.write(CONSUMER, "implementation.py", "value = 1")
        self.commit(CONSUMER)
        for name in ("exported", "unrelated", "imported", "integration"):
            self.execute(name, self.observe())
        self.assertEqual(self.observe()["status"], "checks_passed")
        index = self.repos[CONSUMER] / ".git/index"
        for flag in ("assume-unchanged", "skip-worktree"):
            self.git(CONSUMER, "update-index", "--" + flag, "implementation.py")
            self.write(CONSUMER, "implementation.py", "value = 2")
            self.assertEqual(self.git(CONSUMER, "status", "--porcelain"), "")
            before = index.read_bytes()
            changed = self.observe()
            self.assertEqual(changed["rerun"], ["imported", "integration"])
            self.assertEqual(changed["checks"]["imported"]["reason"], "checkout_unverified")
            self.assertEqual(index.read_bytes(), before)
            self.write(CONSUMER, "implementation.py", "value = 1")
            self.git(CONSUMER, "update-index", "--no-" + flag, "implementation.py")
        self.assertEqual(self.observe()["status"], "checks_passed")

    def test_transient_failure_requires_ordered_fresh_downstream_receipts(self):
        # Simulate an unavailable dependency without changing the Git inputs or argv.
        self.write(CONSUMER, "imported.py", 'import os\nassert not os.getenv("FIXTURE_DOWN"), "offline"')
        self.commit(CONSUMER)
        for name in ("exported", "unrelated", "imported", "integration"):
            self.execute(name, self.observe())
        self.assertEqual(self.observe()["status"], "checks_passed")
        results = self.record["results"]
        original = list(results)
        self.env["FIXTURE_DOWN"] = "1"
        self.execute("imported", self.observe(), "offline")
        failure = results[-1]
        del self.env["FIXTURE_DOWN"]
        results.extend(original)
        self.assertEqual(self.observe()["rerun"], ["imported", "integration"])
        # A premature integration while the prerequisite was failed cannot count either.
        self.execute("integration", self.observe())
        early = results[-1]
        self.execute("imported", self.observe())
        self.assertEqual(results[-1]["snapshot"], failure["snapshot"])
        results.extend([early, original[-1], failure])
        repaired = self.observe()
        self.assertEqual(repaired["rerun"], ["integration"])
        self.assertEqual(repaired["checks"]["exported"]["attempt_id"], "exported-0")
        self.assertEqual(repaired["checks"]["unrelated"]["attempt_id"], "unrelated-1")
        self.assertEqual(failure["status"], "fail")
        self.execute("integration", repaired)
        passed = self.observe()
        self.assertEqual(passed["status"], "checks_passed")
        results.extend(list(results))
        self.assertEqual(self.observe(), passed)
        # A new producer attempt affects its consumer and final, not its sibling.
        self.execute("exported", passed)
        self.assertEqual(self.observe()["rerun"], ["imported", "integration"])
        results.append(dict(original[0], status="fail", assertion="conflict"))
        with self.assertRaises(subprocess.CalledProcessError):
            self.observe()

    def test_complete_closure_observes_tracked_inputs_and_keeps_final_integration_candidate_bound(self):
        self.record["checks"]["exported"]["input_closure"] = {"complete": True, "paths": []}
        self.git(CONSUMER, "add", "-f", "received.json")
        self.commit(CONSUMER)
        self.record["checks"]["imported"]["input_closure"] = {"complete": True, "paths": []}
        for check in ("exported", "unrelated", "imported", "integration"):
            self.execute(check, self.observe())
        base = self.observe()
        self.write(PRODUCER, "notes.txt", "unrelated change")
        self.commit(PRODUCER)
        changed = self.observe()
        self.assertEqual(changed["rerun"], ["integration"])
        self.assertEqual(changed["checks"]["imported"]["attempt_id"], "imported-2")
        self.assertNotEqual(changed["checks"]["integration"]["snapshot"],
                            base["checks"]["integration"]["snapshot"])
        self.write(PRODUCER, "fixture.txt", "different fixture")
        self.commit(PRODUCER)
        self.assertEqual(self.observe()["rerun"], ["exported", "imported", "integration"])
        closure = self.record["checks"]["unrelated"]["input_closure"]
        self.write(PRODUCER, ".gitignore", "local-input.txt\n")
        self.commit(PRODUCER)
        self.write(PRODUCER, "local-input.txt", "untracked fixture")
        closure["paths"] = ["local-input.txt"]
        self.assertIsNone(self.observe()["checks"]["unrelated"]["snapshot"])

    def test_search_stays_in_selected_worktree_even_from_another_checkout(self):
        tree = self.root / "W"
        self.git(CONSUMER, "worktree", "add", "-q", "--detach", str(tree))
        sibling = self.root / "W-other"
        sibling.mkdir()
        (tree / "src").mkdir()
        nested = tree / "src/nested"
        self.git(PRODUCER, "worktree", "add", "-q", "--detach", str(nested))
        for directory in (sibling, self.repos[CONSUMER], nested, self.repos[PRODUCER]):
            (directory / "outside").write_text("needle")
        (tree / "src/right").write_text("needle")
        (tree / "src/link").symlink_to(sibling)
        (tree / "src/file").symlink_to(sibling / "outside")

        def search(path, root=tree, repository=CONSUMER, code=0):
            command = self.skill_command("SKILL.md", "scoped_search.py", {
                "$repository": repository, "$verified_root": str(root), "$relative_path": str(path),
                "$literal": "needle"})
            run = subprocess.run(
                command,
                cwd=self.repos[CONSUMER], env=self.env, text=True, capture_output=True)
            self.assertEqual(run.returncode, code, run.stderr + run.stdout)
            return json.loads(run.stdout)

        self.assertEqual(search("src")["matches"], ["src/right"])
        self.assertEqual(search("src/right")["matches"], ["src/right"])
        self.assertEqual(search("outside", self.repos[PRODUCER], PRODUCER)["matches"], ["outside"])
        for path in ("..", "../W-other", sibling, self.repos[PRODUCER], "src/link/outside",
                     "src/file", "src/nested/outside", ".git", "src/../src", ":(glob)**"):
            with self.subTest(path=path):
                self.assertEqual(search(path, code=2)["status"], "unverified")
        for root, repo in ((self.root, CONSUMER), (tree, PRODUCER), (tree / "src", CONSUMER)):
            self.assertEqual(search(".", root, repo, code=2)["status"], "unverified")

    def test_bound_caller_owns_origin_but_still_needs_a_physical_tree(self):
        from scoped_search import search_bound
        tree = self.repos[PRODUCER]
        self.git(PRODUCER, "remote", "remove", "origin")
        (tree / "alias").symlink_to(self.repos[CONSUMER])
        self.git(CONSUMER, "worktree", "add", "-q", "--detach", str(tree / "other"))
        self.assertEqual(search_bound(tree, ".", "fixture")["matches"], ["fixture.txt"])
        for root, path in ((tree, "../consumer"), (tree, "alias/effect.txt"), (tree, "other"),
                           (tree / "alias", "."), (self.root, ".")):
            with self.assertRaises(ValueError):
                search_bound(root, path, "original")

    def test_search_background_collection_and_limits(self):
        from scoped_search import collect
        import shutil
        git = shutil.which("git")
        wrapper = self.root / "git"
        wrapper.write_text(
            '#!/bin/sh\ncase " $* " in *" ls-files "*)\n'
            '  echo scan >> "$HOME/starts"\n'
            '  while ! test -f "$HOME/ready"; do sleep 0.03; done;;\n'
            'esac\nexec ' + shlex.quote(git) + ' "$@"\n')
        wrapper.chmod(0o700)
        home = Path(self.env["HOME"])

        def start(path):
            job = subprocess.Popen(
                [sys.executable, "-B", str(CLI.with_name("scoped_search.py")),
                 "--repository", CONSUMER, "--root", str(self.repos[CONSUMER]), "--path", path, "token"],
                cwd=self.root, env=dict(self.env, PATH=str(self.root) + os.pathsep + self.env["PATH"]),
                stdout=subprocess.PIPE)
            self.addCleanup(job.wait, timeout=15)
            self.addCleanup((home / "ready").touch)
            return job

        for number in range(25):
            self.write(CONSUMER, f"item-{number}", "token")
        job = start(".")
        for _ in range(2):
            self.assertEqual(collect(job, 0.05), {"status": "running", "pid": job.pid})
        # Independent work releases the tool. Only the original job may finish.
        self.assertEqual(self.git(PRODUCER, "show", "HEAD:fixture.txt"), "fixture")
        (home / "ready").touch()
        result = collect(job, 15)
        self.assertEqual((result["status"], len(result["matches"])), ("partial", 20))
        self.assertEqual((home / "starts").read_text().splitlines(), ["scan"])
        self.assertEqual(collect(start("item-1"), 15)["matches"], ["item-1"])
        self.assertEqual(collect(start("effect.txt"), 15), {"status": "no_match", "matches": []})
        self.write(CONSUMER, "long", "x" * 1048576 + "token")
        self.assertEqual(collect(start("long"), 15), {"status": "partial", "matches": []})
        wrapper.write_text("#!/bin/sh\nexit 4\n")
        self.assertEqual(collect(start("effect.txt"), 15)["status"], "failed")

    def skill_command(self, document, script, values):
        skill = CLI.parents[2] / "skills/deliver-spec" / document
        commands = [shlex.split(line) for line in skill.read_text().splitlines()
                    if line.startswith("python3 -B ") and script in line]
        self.assertEqual(len(commands), 1)
        prefix = ["python3", "-B", "$AIWB_ROOT/tools/delivery-check/" + script]
        self.assertEqual(commands[0][:3], prefix)
        return [sys.executable, "-B", str(CLI.with_name(script)),
                *(values.get(arg, arg) for arg in commands[0][3:])]

    def test_progress_keeps_target_pickup_execution_and_completion_independent(self):
        assignment = dict(repository=CONSUMER, checkout=str(self.repos[CONSUMER]),
                          candidate=self.git(CONSUMER, "rev-parse", "HEAD"), attempt_id="current",
                          sender=SENDER, recipient=RECIPIENT, message_id=MESSAGE)
        identity = dict(assignment, task_id=self.record["task_id"], run_id=self.record["run_id"],
                        contract=self.record["project"]["issue_body_sha256"])
        send = dict(id="send", seq=1, session=SENDER, kind="submitted", identity=identity)
        accept = dict(id="ack", seq=2, session=RECIPIENT, kind="accepted", identity=identity,
                      evidence_refs=["pickup"])
        events = [send, dict(accept, session=MESSAGE), dict(accept, id="old", seq=3,
                                                           identity=dict(identity, attempt_id="old"))]
        self.record["message"] = dict(assignment=assignment, events=events, aggregate="success")
        self.assertNotIn("progress", self.observe()["message"])
        command = self.skill_command("references/threads.md", CLI.name,
                                     {"$record": str(self.root / "record.json")})
        observed = json.loads(subprocess.check_output(command, cwd=self.root, env=self.env))["message"]
        self.assertTrue(observed["submitted"])
        self.assertFalse(observed["received"])
        progress = observed["progress"]
        self.assertFalse(progress["accepted"] or progress["completed"])
        self.assertEqual(progress["activity"], "unknown")
        events.extend([dict(accept, id="work", seq=5, kind="generating"),
                       dict(accept, id="mine", seq=4), send])
        progress = self.observe("--progress")["message"]["progress"]
        self.assertTrue(progress["accepted"])
        self.assertEqual(progress["activity"], "generating")
        self.assertEqual(progress["feedback"]["action"], "update")
        self.assertFalse(progress["completed"])
        events.append(dict(accept, id="done", seq=6, kind="completed", evidence_refs=["result"]))
        self.assertTrue(self.observe("--progress")["message"]["progress"]["completed"])

    def test_receipt_requires_an_attempt_bound_transcript_boundary_and_its_own_cwd(self):
        target = self.repos[CONSUMER]
        log = self.root / f"{RECIPIENT}.jsonl"
        unrelated = {"type": "user", "sessionId": RECIPIENT, "cwd": str(target)}
        log.write_text(json.dumps(unrelated) + "\n")
        prefix = log.read_bytes()
        assignment = {
            "attempt_id": "receipt-attempt", "repository": CONSUMER, "checkout": str(target),
            "candidate": self.git(CONSUMER, "rev-parse", "HEAD"),
            "sender": SENDER, "recipient": RECIPIENT, "message_id": MESSAGE,
        }
        identity = {**assignment, "run_id": self.record["run_id"], "task_id": self.record["task_id"],
                    "contract": self.record["project"]["issue_body_sha256"]}
        submitted = {"id": "send", "kind": "submitted", "session": SENDER, "identity": identity}
        self.record["message"] = {"assignment": assignment, "destination_transcript": str(log),
                                  "events": [submitted]}
        receipt = {"type": "attachment", "sessionId": RECIPIENT,
                   "attachment": {"type": "queued_command", "origin": {"kind": "peer", "msg_id": MESSAGE}}}
        with log.open("a") as stream:
            stream.write(json.dumps(receipt) + "\n")
        self.assertFalse(self.observe()["message"]["received"])
        submitted["destination_boundary"] = {
            "path": str(log), "offset": len(prefix), "sha256": hashlib.sha256(prefix).hexdigest()}
        self.assertFalse(self.observe()["message"]["received"])
        receipt["cwd"] = str(target)
        with log.open("a") as stream:
            stream.write(json.dumps(receipt) + "\n")
        self.assertTrue(self.observe()["message"]["received"])
        submitted["destination_boundary"]["sha256"] = "f" * 64
        self.assertFalse(self.observe()["message"]["received"])
        submitted["destination_boundary"]["sha256"] = hashlib.sha256(prefix).hexdigest()
        self.record["project"]["issue_body_sha256"] = "1" * 64
        self.assertFalse(self.observe()["message"]["received"])

    def test_uncertain_delivery_reads_actual_destination_before_replay(self):
        target = self.repos[CONSUMER]
        log = self.root / f"{RECIPIENT}.jsonl"
        assignment = {
            "attempt_id": "current-attempt",
            "repository": CONSUMER,
            "checkout": str(target),
            "candidate": self.git(CONSUMER, "rev-parse", "HEAD"),
            "sender": SENDER,
            "recipient": RECIPIENT,
            "message_id": MESSAGE,
        }
        identity = {**assignment, "run_id": self.record["run_id"], "task_id": self.record["task_id"],
                    "contract": self.record["project"]["issue_body_sha256"]}
        effect = f"{identity['run_id']}/{identity['attempt_id']}/{MESSAGE}\n"
        self.record["message"] = {
            "assignment": assignment,
            "destination_transcript": str(log),
            "effect": {"path": "effect.txt", "sha256": hashlib.sha256(effect.encode()).hexdigest()},
            "events": [
                {"id": "send", "kind": "submitted", "session": SENDER, "identity": identity,
                 "destination_boundary": {"path": str(log), "offset": 0,
                                          "sha256": hashlib.sha256(b"").hexdigest()},
                 "effect_before": {"path": "effect.txt", "sha256": hashlib.sha256(b"").hexdigest()}},
                {"id": "sender-repeats", "kind": "executed", "session": SENDER, "identity": identity,
                 "evidence_refs": ["sender report"]},
                {"id": "old", "kind": "executed", "session": RECIPIENT,
                 "identity": {**identity, "candidate": "1" * 40}, "evidence_refs": ["old result"]},
                {"id": "other", "kind": "executed", "session": RECIPIENT,
                 "identity": {**identity, "repository": PRODUCER}, "evidence_refs": ["wrong repository"]},
                {"id": "late", "kind": "executed", "session": RECIPIENT,
                 "identity": {**identity, "attempt_id": "superseded"}, "evidence_refs": ["delayed result"]},
                {"id": "claimed-receipt", "kind": "received", "session": SENDER, "identity": identity},
            ],
        }
        self.record["message"]["events"].append(self.record["message"]["events"][0])

        pending = self.observe()
        self.assertEqual(pending["message"], {"submitted": True, "received": False,
                                              "execution": "unknown", "effect": "unknown"})
        self.assertEqual(pending["status"], "pending")

        def append_effect():
            with (target / "effect.txt").open("a") as stream:
                stream.write(effect)

        append_effect()  # The synthetic executor committed the side effect and its response was lost.
        self.assertEqual(self.git(CONSUMER, "status", "--porcelain"), "M effect.txt")
        if self.observe()["message"]["effect"] != "present":
            append_effect()  # A second append would prove unsafe replay in this fixture.
        self.assertEqual((target / "effect.txt").read_text(), effect)
        self.assertEqual(self.observe()["message"]["execution"], "unknown")

        event = {"type": "attachment", "sessionId": RECIPIENT,
                 "attachment": {"type": "queued_command", "origin": {"kind": "peer", "msg_id": MESSAGE}}}
        wrong = {**event, "cwd": str(self.repos[PRODUCER])}
        log.write_text(json.dumps(wrong) + "\n" +
                       json.dumps({"type": "user", "sessionId": RECIPIENT, "cwd": str(target)}) + "\n" +
                       json.dumps(event) + "\n")
        self.assertFalse(self.observe()["message"]["received"])
        event["cwd"] = str(target)
        with log.open("a") as stream:
            for row in ({**event, "isSidechain": True}, event, event):
                stream.write(json.dumps(row) + "\n")
        result = self.observe()
        self.assertTrue(result["message"]["received"])
        self.assertEqual(result["message"]["execution"], "unknown")
        execution = {"id": "current", "kind": "executed", "session": RECIPIENT, "identity": identity,
                     "evidence_refs": ["destination run log"]}
        self.record["message"]["events"].extend([execution, execution])
        checked = self.observe()
        self.assertEqual(checked["message"]["execution"], "reported")
        self.assertEqual(checked["status"], "pending")
        self.assertEqual(checked, self.observe())
        self.assertEqual((target / "effect.txt").read_text(), effect)

        self.commit(CONSUMER)
        self.assertEqual(self.observe()["message"]["effect"], "unknown")
        assignment.update(attempt_id="new-attempt", candidate=self.git(CONSUMER, "rev-parse", "HEAD"))
        new_identity = {**identity, **assignment}
        new_submission = {"id": "new", "kind": "submitted", "session": SENDER, "identity": new_identity}
        self.record["message"]["events"].append(new_submission)
        new_result = self.observe()["message"]
        self.assertTrue(new_result["submitted"])
        self.assertFalse(new_result["received"])
        self.assertEqual(new_result["effect"], "unknown")
        prefix = log.read_bytes()
        new_submission["destination_boundary"] = {
            "path": str(log), "offset": len(prefix), "sha256": hashlib.sha256(prefix).hexdigest()}
        self.assertFalse(self.observe()["message"]["received"])
        with log.open("a") as stream:
            stream.write(json.dumps(event) + "\n")  # A delayed duplicate UUID is ambiguous too.
        self.assertFalse(self.observe()["message"]["received"])

    def test_required_conditions_change_the_snapshot_or_leave_check_pending(self):
        check_id = "imported"
        check = self.record["checks"][check_id]
        self.write(CONSUMER, "fixture-local.txt", "first")
        check["fixtures"] = ["fixture-local.txt"]
        self.execute("exported", self.observe())
        self.execute(check_id, self.observe())
        known = self.observe()["checks"][check_id]
        self.assertEqual(known["status"], "pass")
        self.write(CONSUMER, "fixture-local.txt", "changed")
        changed = self.observe()["checks"][check_id]
        self.assertEqual(changed["status"], "pending")
        self.assertNotEqual(changed["snapshot"], known["snapshot"])
        self.write(CONSUMER, "fixture-local.txt", "first")
        self.assertEqual(self.observe()["checks"][check_id]["status"], "pass")

        check["command"].insert(1, "-I")
        changed = self.observe()["checks"][check_id]
        self.assertEqual(changed["status"], "pending")
        self.assertNotEqual(changed["snapshot"], known["snapshot"])
        check["command"].remove("-I")
        self.write(CONSUMER, "received.json", '{"original": "wrong version"}')
        mismatched = self.observe()["checks"][check_id]
        self.assertEqual(mismatched["reason"], "consumed_artifact_mismatch")
        self.assertIsNone(mismatched["snapshot"])
        self.write(CONSUMER, "received.json", '{"original": "ok"}')
        self.git(CONSUMER, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "--allow-empty", "-qm", "new candidate")
        self.assertNotEqual(self.observe()["checks"][check_id]["snapshot"], known["snapshot"])

        check.pop("runtime")
        self.assertEqual(self.observe()["checks"][check_id]["reason"], "check_conditions_unknown")
        check["runtime"] = sys.version.split()[0]
        check["requires"].append("missing-check")
        missing = self.observe()
        self.assertEqual(missing["checks"][check_id]["reason"], "dependency_unknown")
        self.assertIn("missing-check", missing["checks"][check_id]["requires"])
        self.assertIn("integration", missing["rerun"])
        self.record["checks"].pop("integration")
        self.assertEqual(self.observe()["reason"], "final_integration_undeclared")

    def test_resume_returns_only_current_failed_assertion_candidate_and_refs(self):
        resume = self.root / "resume.json"
        candidate = self.git(CONSUMER, "rev-parse", "HEAD")
        claim = {"id": "failed", "assertion": "consumer reads the new export", "status": "fail",
                 "evidence_refs": ["reports/consumer-check.json"]}
        source = {
            "schema_version": 1,
            "status": "incomplete",
            "task": {"task_id": self.record["task_id"], "name": "Synthetic"},
            "project": {**self.record["project"], "issue_number": 42},
            "candidate": {"clean": True, "commit": candidate},
            "unresolved": [claim, {"id": "pending", "assertion": "unexecuted", "status": "pending"}],
            "history": {"payload": "archived approval from another project"},
            "verified": [{"id": "old"}],
            "decisions": [{"text": "archived approval"}],
        }
        resume.write_text(json.dumps(source))
        current = self.observe("--resume", str(resume))
        self.assertEqual(current["repair"], {
            "candidate": candidate,
            "failures": [{"assertion": claim["assertion"], "evidence_refs": claim["evidence_refs"]}],
        })
        self.assertEqual(current, self.observe("--resume", str(resume)))
        self.assertEqual(current["status"], "pending")
        source["project"]["issue_body_sha256"] = "1" * 64
        resume.write_text(json.dumps(source))
        self.assertEqual(self.observe("--resume", str(resume))["repair"], {"status": "pending",
                         "reason": "resume_scope_mismatch"})
        source["project"]["issue_body_sha256"] = self.record["project"]["issue_body_sha256"]
        source["candidate"]["commit"] = "1" * 40
        resume.write_text(json.dumps(source))
        self.assertEqual(self.observe("--resume", str(resume))["repair"], {"status": "pending",
                         "reason": "resume_candidate_mismatch"})


if __name__ == "__main__":
    unittest.main()
