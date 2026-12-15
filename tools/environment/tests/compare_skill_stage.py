"""Opt-in fixed local requests. Count bytes and direct fixture calls, never model usage."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from test_skill_read import DeliveryStages, HERE, parcel
from env import parse_frontmatter_text
from skill_read import load_skill, load_stage, package_digest


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


# A fixed local recipient. Instruction text and receipts are data, never commands.
RECIPIENT = """
import json, sys, unittest
from pathlib import Path
request = json.load(sys.stdin)
owner = request['owner']
assert owner in request['cards'] and request['documents'][owner + '/SKILL.md']
calls = []
def observe(event, args):
    if event == 'subprocess.Popen':
        name = next((Path(a).stem for a in args[1] if str(a).endswith('.py')), None)
        calls.append(name or ('git' if Path(args[0]).name == 'git' else 'query'))
sys.addaudithook(observe)
if owner == 'parcel':
    import subprocess
    rows = []
    for op in request['operations']:
        assert op in ('show', 'archive')
        assert '## ' + op.title() in request['documents']['parcel/SKILL.md']
        assert 'support/SKILL.md' in request['documents']
        if op == 'show':
            assert 'parcel/references/fields.md' in request['documents']
        result = subprocess.check_output([sys.executable, '-I', '-B', '-c',
            "import json,sys; print(json.load(open('records.json'))[sys.argv[1]])", op])
        rows.append(result.decode().strip())
else:
    assert owner == 'deliver-spec'
    op, = request['operations']
    docs = request['documents']
    body = docs['deliver-spec/SKILL.md']
    assert {'preflight': '## 1. Read-only', 'review': '## 5. Serial integration',
            'closeout': '## 7. Final acceptance'}[op] in body
    assert 'First-turn hard gate' in body and 'Mandatory review gate' in body
    assert 'deliver-spec/references/run-record.md' in docs
    assert 'deliver-spec/references/spec-acceptance.md' in docs
    if op in ('review', 'closeout'):
        assert '同一 QA 助手兼设计与执行 ≠ 独立 QA' in docs['self-test-report/SKILL.md']
    if op == 'closeout':
        assert 'writing-docs/SKILL.md' in docs and 'self-test-report/assets/report-template.md' in docs
    sys.path.insert(0, sys.argv[1])
    tests = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[2:])
    result = unittest.TextTestRunner().run(tests)
    assert result.wasSuccessful() and result.testsRun and not result.skipped
    rows = result.testsRun
print(json.dumps([rows, calls]))
"""


def measure(case, variant, packages, batches, probe=()):
    cards = {}
    for name, files in packages.items():
        card, error = parse_frontmatter_text(files["SKILL.md"].decode())
        assert not error
        cards[name] = card["description"]
    paths, receipts = [], []
    calls = []
    size = required = 0
    with tempfile.TemporaryDirectory() as root:
        (Path(root) / "records.json").write_bytes(b'{"show":"parcel-7","archive":"archive-7"}')
        for owner, ops, result, keys in batches:
            docs = {key: result["documents"][key] for key in keys}
            paths.extend((result["pin"], key) for key in keys)
            required += sum(len(body.encode()) for body in docs.values())
            data = encode(dict(cards=cards, owner=owner, operations=ops, documents=docs))
            size += len(data)
            output = subprocess.check_output([sys.executable, "-I", "-B", "-c", RECIPIENT, *probe],
                                             input=data, cwd=root)
            rows, observed = json.loads(output)
            calls.extend(observed)
            receipts.extend(rows if isinstance(rows, list) else [rows])
    print(json.dumps(dict(case=case, variant=variant, requests=len(batches), card_bytes=len(encode(cards))*len(batches),
                          required_bytes=required, request_bytes=size, duplicate_paths=len(paths)-len(set(paths)),
                          direct_calls={name: calls.count(name) for name in sorted(set(calls))},
                          receipts=receipts)), flush=True)
    return receipts


def queries():
    packages, routes = parcel()
    pin = package_digest(packages)
    args = dict(name="parcel", packages=packages, pin=pin)
    plan = dict(pin=pin, routes=routes)
    for ops, expected in [(["show"], ["parcel-7"]), (["show", "archive"], ["parcel-7", "archive-7"])]:
        case = "+".join(ops)
        separate = []
        for op in ops:
            doc = load_skill(**args, operation=op, plan=plan)
            separate.append(("parcel", [op], doc, doc["documents"]))
        merged = dict(routes)
        merged["lookup"] = [item for op in ops for item in merged.pop(op)]
        old = load_skill(**args, operation="lookup", plan=dict(pin=pin, routes=merged))
        new = load_stage(**args, operations=ops, plan=plan)
        assert new["mode"] == old["mode"] == "selected"
        assert measure(case, "separate", packages, separate) == expected
        assert measure(case, "p0-combined", packages, [("parcel", ops, old, old["documents"])]) == expected
        assert measure(case, "stage", packages, [(new["owner"], ops, new, new["required"])]) == expected


def delivery():
    DeliveryStages.setUpClass()
    fixture = DeliveryStages()
    checks = HERE.parents[1] / "delivery-check"
    tasks = HERE.parents[2] / "skills/memorynexus-task-entry/tests"
    check = "test_delivery_check.DeliveryCheckTest.test_"
    for case, op, probe in [
        ("role+denied", "preflight", [checks, "test_delivery_check.ReadRecovery"]),
        ("resume", "preflight", [tasks, "test_resume.ResumeTest.test_trusted_resume_root_and_recovery_actions"]),
        ("candidate", "review", [checks, check + "review_current_worktree_distinguishes_all_layers"]),
        ("repair", "review", [checks, check + "affected_checks_retain_unrelated_evidence_and_require_final_integration",
                              check + "uncertain_delivery_reads_actual_destination_before_replay"]),
        ("qa", "closeout", [checks, check + "independent_check_binds_distinct_people_and_actual_observation"]),
    ]:
        new = fixture.stage(op)
        assert new["mode"] == "selected"
        old = load_skill(name="deliver-spec", operation=op, packages=fixture.packages, pin=fixture.pin)
        assert old["mode"] == "full" and new["required_bytes"] < sum(
            len(old["documents"][key].encode()) for key in new["required"])
        for variant, result in (("original", old), ("stage", new)):
            # Same companion budget on both sides. Compare only the entry change.
            batches = [("deliver-spec", [op], result, new["required"])]
            assert measure(case, variant, fixture.packages, batches, probe) == [len(probe) - 1]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to preserve the independent assertions.")
    queries()
    delivery()
