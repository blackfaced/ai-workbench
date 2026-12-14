"""Choose Markdown for an explicit operation in a caller-verified package set."""
import hashlib
import json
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


def sections(body):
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
        elif re.match(r" {0,3}#{1,2}[ \t]", raw):
            yield title, lines
            title, lines = raw.strip(), []
        lines.append(line)
    if fence:
        raise ValueError("unclosed fence")
    yield title, lines


def catalog_lines(lines, optional, keep):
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
    if not found & keep:
        raise ValueError("catalog entry missing")
    return selected


def select(packages, documents, name, plan, operation):
    routes, catalog = plan["routes"], plan.get("catalog")
    if not isinstance(routes, dict) or set(plan) - {"pin", "routes", "catalog"}:
        raise ValueError("invalid plan")
    if operation not in routes:
        return documents, "unknown_operation"
    entry = name + "/SKILL.md"
    optional = set()
    for key, items in routes.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(items, list) or not items:
            raise ValueError("invalid route")
        for item in items:
            if not isinstance(item, str) or item in optional or item == catalog or item == "SKILL.md":
                raise ValueError("conflicting route")
            if not item.startswith("## ") and name + "/" + item not in documents:
                raise ValueError("missing file")
            optional.add(item)
    keep = set(routes[operation])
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
                block = catalog_lines(block, optional, keep)
            elif title not in keep:
                continue
        lines.extend(block)
    if seen != headings:
        raise ValueError("missing section")
    selected[entry] = "".join(lines)
    # The package checker resolves inline file links, not label definitions or
    # heading anchors. Keep the originals when trimming could break either.
    if any(re.search(r"(?m)^ {0,3}\[[^\]\n]+\]:", text) for text in documents.values()):
        raise ValueError("reference-style links")
    if headings - keep and any(re.search(r"\]\((?:[^)\s]*SKILL\.md)?#", text)
                               for text in selected.values()):
        raise ValueError("unresolved section reference")
    resources["SKILL.md"] = selected[entry].encode()
    validate_references({**packages, name: resources})
    return selected, "matched"


def load_skill(*, name, operation, packages, pin, plan=None, manual=False):
    """Return selected text, verified full text, or no documents on a source failure."""
    try:
        if package_digest(packages) != pin:
            raise ValueError("pin mismatch")
        validate_references(packages)
        documents = {f"{pkg}/{path}": data.decode("utf-8")
                     for pkg, files in packages.items() for path, data in files.items()
                     if path.endswith(".md")}
        meta, error = parse_frontmatter_text(documents[package_name(name) + "/SKILL.md"])
        if error or meta.get("name", "").strip("'\"") != name or not meta.get("description"):
            raise ValueError("invalid skill")
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"mode": "blocked", "reason": "unverified_source", "documents": {}}

    full = documents
    mode, reason = "full", "manual" if manual else "no_plan"
    if not manual and plan is not None:
        if not isinstance(plan, dict) or plan.get("pin") != pin:
            reason = "changed_source"
        else:
            try:
                documents, reason = select(packages, full, name, plan, operation)
                if reason == "matched":
                    mode = "selected"
            except (ValueError, KeyError, TypeError):
                reason = "invalid_plan"
    return dict(mode=mode, reason=reason, pin=pin, documents=documents,
                bytes=sum(len(s.encode()) for s in documents.values()),
                characters=sum(map(len, documents.values())),
                full_bytes=sum(len(s.encode()) for s in full.values()),
                full_characters=sum(map(len, full.values())))
