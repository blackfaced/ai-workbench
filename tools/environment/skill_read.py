"""Choose Markdown for an explicit operation in a caller-verified package set."""
import hashlib
import json
import posixpath
import re

from env import parse_frontmatter_text
from project_skill_packages import package_name, relative_path, validate_references


def package_digest(packages):
    """Hash the complete mapped inventory, including non-Markdown dependencies."""
    inventory = []
    for name, files in packages.items():
        package_name(name)
        if not isinstance(files, dict) or not files:
            raise ValueError("empty package")
        for path, data in files.items():
            relative_path(path)
            if not isinstance(data, bytes):
                raise ValueError("expected file bytes")
            inventory.append((name, path, hashlib.sha256(data).hexdigest()))
    raw = json.dumps(sorted(inventory), separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def sections(body, *, include_subheadings=False):
    """Split at level 1/2 ATX headings outside frontmatter and fenced examples."""
    header, fence = True, ""
    title, lines = "", []
    for i, line in enumerate(body.splitlines(keepends=True)):
        raw = line.rstrip("\r\n")
        if header:
            if i and raw.strip() == "---":
                header = False
        elif fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*[ \t]*", raw):
                fence = ""
        elif match := re.match(r" {0,3}(`{3,}|~{3,})", raw):
            fence = match[1]
        elif re.match(r" {0,3}#{1,2}[ \t]", raw) or (
                include_subheadings and re.match(r" {0,3}###[ \t]", raw)):
            yield title, lines
            title, lines = raw.strip(), []
        lines.append(line)
    if fence:
        raise ValueError("unclosed fence")
    yield title, lines


def catalog_lines(lines, optional, keep, *, groups=()):
    selected = [lines[0]]
    found = set()
    for line in lines[1:]:
        if not line.strip():
            selected.append(line)
            continue
        links = re.findall(r"\]\(([^)\s#]+)(?:#[^)]*)?\)", line)
        if (not re.match(r"^[-*+] ", line) or len(links) != 1
                or links[0] not in optional or links[0] in found):
            raise ValueError("ambiguous catalog")
        found.add(links[0])
        if links[0] in keep:
            selected.append(line)
    if not found & keep or any(found.isdisjoint(items) for items in groups):
        raise ValueError("catalog entry missing")
    return selected


def select(packages, documents, name, plan, operation, *, stage=False):
    operations = operation if stage else [operation]
    routes, catalog = plan["routes"], plan.get("catalog")
    allowed = {"pin", "routes", "catalog"}
    if stage:
        allowed.update({"owner", "on_demand"})
    if not isinstance(routes, dict) or set(plan) - allowed or plan.get("owner", name) != name:
        raise ValueError("invalid plan")
    if not isinstance(operations, list) or not operations or any(op not in routes for op in operations):
        return documents, "unknown_operation"
    entry = name + "/SKILL.md"
    optional = set()
    for key, items in routes.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(items, list) or not items:
            raise ValueError("invalid route")
        if len(set(items)) != len(items):
            raise ValueError("duplicate route item")
        for item in items:
            if not isinstance(item, str) or item == catalog or item == "SKILL.md":
                raise ValueError("invalid route item")
            if item in optional and (not stage or item.startswith("## ")):
                raise ValueError("conflicting route")
            if not item.startswith("## ") and name + "/" + item not in documents:
                raise ValueError("missing file")
            optional.add(item)
    groups = [routes[op] for op in dict.fromkeys(operations)]
    keep = {item for items in groups for item in items}
    references = plan.get("on_demand", {})
    if not isinstance(references, dict):
        raise ValueError("invalid references")
    routed = {name + "/" + item for item in optional}
    for path, needs in references.items():
        if (path not in documents or path == entry or path in routed
                or not isinstance(needs, list) or any(op not in routes for op in needs)):
            raise ValueError("invalid reference")
    selected = dict(documents)
    resources = dict(packages[name])
    for item in optional - keep:
        if not item.startswith("## "):
            del selected[name + "/" + item]
            del resources[item]
    headings = {h for h in optional if h.startswith("## ")}
    if catalog is not None:
        if not isinstance(catalog, str) or not catalog.startswith("## "):
            raise ValueError("invalid catalog")
        headings.add(catalog)
    seen, lines = set(), []
    for title, block in sections(documents[entry]):
        if title in headings:
            if title in seen:
                raise ValueError("duplicate heading")
            seen.add(title)
            if title == catalog:
                block = catalog_lines(block, optional, keep, groups=groups)
            elif title not in keep:
                continue
        lines.extend(block)
    if seen != headings:
        raise ValueError("missing section")
    selected[entry] = "".join(lines)
    # The package checker resolves inline file links, not label definitions or
    # heading anchors. Keep the originals when trimming could break either.
    for path, text in documents.items():
        for target in re.findall(r"(?m)^ {0,3}\[[^\]\n]+\]:[ \t]*(.*)$", text):
            # External definitions in an unchanged companion cannot target a removed file.
            if not (stage and path != entry and target.startswith(("https://", "http://"))):
                raise ValueError("reference-style links")
    if headings - keep:
        anchors = [title.rsplit("{#", 1)[1][:-1]
                   for title, _ in sections(selected[entry], include_subheadings=True)
                   if "{#" in title and title.endswith("}")]
        for path, text in selected.items():
            for link, anchor in re.findall(r"\]\(([^)\s]*SKILL\.md|)#([^)]*)", text):
                if not stage:
                    raise ValueError("unresolved section reference")
                target = posixpath.normpath(posixpath.join(posixpath.dirname(path), link)) if link else path
                if target != entry:
                    continue  # This companion was not sliced.
                if anchors.count(anchor) != 1:
                    raise ValueError("unresolved section reference")
    resources["SKILL.md"] = selected[entry].encode()
    validate_references({**packages, name: resources})
    return selected, "matched"


def load_skill(*, name, operation, packages, pin, plan=None, manual=False):
    """Return selected text, verified full text, or no documents on a source failure."""
    return _load(name, operation, packages, pin, plan, manual, stage=False)


# The original package reader also serves callers with no workflow intent.
_TEXT_ONLY = object()


# Explicit choices only. Each row is (owner, required entries, effects, client evidence).
# An entry supplies text, never another driver, approval or execution receipt.
_COMPOSITIONS = {
    "clarify": ("grilling", (), (), ("fresh-context",)),
    "grill-me": ("grill-me", ("grilling",), (), ("fresh-context", "skill-tool")),
    "steelman": ("steelman-grill", ("grilling",), (), ("fresh-context",)),
    "grill-with-docs": ("grill-with-docs", ("grilling", "domain-modeling"),
                        ("write-domain",), ("fresh-context", "skill-tool")),
    "design": ("codebase-design", (), (), ()),
    "domain": ("domain-modeling", (), ("write-domain",), ()),
    "test-design": ("test-design", (), (), ()),
    "tdd": ("tdd", (), (), ()),
    "review": ("code-review", (), (), ("parallel-review",)),
    "write-agents": ("writing-for-agents", (), (), ()),
    "write-docs": ("writing-docs", ("writing-for-agents",), (), ()),
    "report": ("self-test-report", ("writing-docs", "writing-for-agents"), (), ()),
    "retro": ("retro", ("writing-for-agents",), (), ("skill-tool",)),
    "reflect": ("reflect-bug", (), (), ()),
    "lessons": ("review-lessons", (), (), ()),
    "setup": ("setup-aiwb", ("setup-matt-pocock-skills",), ("setup",), ("verified-baseline",)),
    "handoff": ("handoff-to-dev", (), ("handoff",), ()),
    "launch": ("handoff-to-dev", (), ("launch",), ("remote-launch",)),
    "resume": ("handoff-to-dev", (), ("resume",), ("remote-resume",)),
    "collect": ("collect-from-dev", (), ("collect",), ()),
}


def _policy_gap(policy, packages, capabilities):
    """The client reports all matches, including conflicts, after project discovery."""
    if (not isinstance(policy, dict) or set(policy) != {"sources", "capabilities"}
            or not isinstance(policy["sources"], dict) or not isinstance(packages, dict)
            or not isinstance(policy["capabilities"], list)
            or not all(isinstance(item, str) for item in policy["capabilities"])):
        return "invalid_policy"
    if not set(capabilities).issubset(policy["capabilities"]):
        return "missing_capability"
    try:
        for name, files in packages.items():
            if policy["sources"].get(name) != [package_digest({name: files})]:
                return "source_conflict"
            _verify_entry(name, files["SKILL.md"].decode())
    except (ValueError, KeyError, TypeError, AttributeError):
        return "unverified_source"
    return None


def _verify_entry(name, text):
    meta, error = parse_frontmatter_text(text)
    if error or meta.get("name", "").strip("'\"") != name or not meta.get("description"):
        raise ValueError("invalid skill")


def _entry_gap(intent, name, packages, scope, grant, ticket_mode):
    """Use the client's explicit intent and separately verified current authority."""
    entries = {
        "delivery": ("deliver-spec", ()),
        "standalone-implement": ("implement", ("commit",)),
        "publish-spec": ("to-spec", ("publish-spec", "label")),
        "publish-tickets": ("to-tickets", ("publish-tickets", "label")),
        "named-memory": ("memorynexus-task-entry", ()),
        "bound-memory": ("memorynexus-task-memory", ()),
    }
    if not isinstance(intent, str):
        return "unknown_intent"
    if intent in _COMPOSITIONS:
        owner, deps, needed, _ = _COMPOSITIONS[intent]
        if not isinstance(packages, dict) or set(packages) != {owner, *deps}:
            return "package_mismatch"
    elif intent in entries:
        owner, needed = entries[intent]
        drivers = {"implement-spec", "implement-batch"} | {n for n, _ in entries.values()}
        drivers.update(n for driver, deps, _, _ in _COMPOSITIONS.values() for n in (driver, *deps))
        if intent == "delivery":
            drivers.difference_update({"test-design", "self-test-report", "writing-docs"})
        if isinstance(packages, dict) and (drivers - {owner}).intersection(packages):
            return "owner_conflict"
    else:
        return "unknown_intent"
    if name != owner:
        return "owner_conflict"
    if intent == "bound-memory":
        # Its protocol is a sibling in the verified native installation.
        return "use_native_binding"
    if ticket_mode != "tracker":
        if intent != "publish-tickets" or ticket_mode not in ("no-label", "local"):
            return "invalid_ticket_mode"
        needed = ("write-tickets",) if ticket_mode == "local" else ("publish-tickets",)
    if not needed:
        return None
    if (not isinstance(scope, dict) or set(scope) != {"repository", "task_id", "target", "contract"}
            or not all(isinstance(v, str) and v.strip() for v in scope.values())
            or not isinstance(grant, dict) or set(grant) != {"scope", "actions"}
            or grant["scope"] != scope or not isinstance(grant["actions"], list)
            or not all(isinstance(a, str) for a in grant["actions"])
            or not set(needed).issubset(grant["actions"])):
        return "verify_authority"
    return None


def load_stage(*, name, operations, packages, pin, plan=None, manual=False,
               intent=_TEXT_ONLY, scope=None, grant=None, ticket_mode="tracker", policy=None):
    """One owner per call. Omit intent for the original text-only loader."""
    deps = capabilities = ()
    if (intent is not _TEXT_ONLY or scope is not None or grant is not None
            or ticket_mode != "tracker" or policy is not None):
        direct = intent in ("read", "fix", "draft", "continue", "files")
        reason = intent if direct else _entry_gap(intent, name, packages, scope, grant, ticket_mode)
        if not reason and intent in _COMPOSITIONS:
            _, deps, _, capabilities = _COMPOSITIONS[intent]
            if operations != [intent] or plan is not None:
                reason = "invalid_operation"
        if not reason and (policy is not None or intent in _COMPOSITIONS):
            if intent == "standalone-implement":
                capabilities = ("skill-tool", "parallel-review")
            reason = _policy_gap(policy, packages, capabilities)
        if reason:
            return dict(mode="direct" if direct else "blocked", reason=reason,
                        owner=None, operations=[], documents={}, required=[], required_bytes=0)
    result = _load(name, operations, packages, pin, plan, manual, stage=True)
    if intent == "publish-tickets" and result["documents"]:
        result["ticket_mode"] = ticket_mode
    entry = name + "/SKILL.md" if result["documents"] else None
    required = [entry, *(dep + "/SKILL.md" for dep in deps)] if entry else []
    if result["mode"] == "selected":
        refs = plan.get("on_demand", {})
        chosen = set(operations)
        required.extend(path for path in sorted(result["documents"]) if path != entry
                        and (path not in refs or not chosen.isdisjoint(refs[path])))
    return dict(result, owner=name if entry else None,
                operations=list(operations) if isinstance(operations, list) else [],
                required=required, required_bytes=sum(len(result["documents"][p].encode()) for p in required))


def _load(name, operations, packages, pin, plan, manual, *, stage):
    try:
        if package_digest(packages) != pin:
            raise ValueError("pin mismatch")
        validate_references(packages)
        documents = {f"{pkg}/{path}": data.decode("utf-8")
                     for pkg, files in packages.items() for path, data in files.items()
                     if path.endswith(".md")}
        _verify_entry(name, documents[package_name(name) + "/SKILL.md"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"mode": "blocked", "reason": "unverified_source", "documents": {}}

    full = documents
    mode, reason = "full", "manual" if manual else "no_plan"
    if not manual and plan is not None:
        if not isinstance(plan, dict) or plan.get("pin") != pin:
            reason = "changed_source"
        else:
            try:
                documents, reason = select(packages, full, name, plan, operations, stage=stage)
                if reason == "matched":
                    mode = "selected"
            except (ValueError, KeyError, TypeError):
                reason = "invalid_plan"
    return dict(mode=mode, reason=reason, pin=pin, documents=documents,
                bytes=sum(len(s.encode()) for s in documents.values()),
                characters=sum(map(len, documents.values())),
                full_bytes=sum(len(s.encode()) for s in full.values()),
                full_characters=sum(map(len, full.values())))
