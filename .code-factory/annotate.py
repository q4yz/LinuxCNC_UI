#!/usr/bin/env python3
"""Put an @intent anchor above every method that strict intent checking
still misses, for a module-level intent record.

    python3 .code-factory/annotate.py report [prefix]       uncovered methods per file
    python3 .code-factory/annotate.py add INT-0017 FILE...   anchor FILE's uncovered methods
    python3 .code-factory/annotate.py new SPEC.yaml          write records from SPEC, anchor, ack-drift

SPEC is a YAML list; each entry is a record (title, symbolName, symbolKind,
layer, reason, why, alternatives, invariants, lessons, tags) plus `files`, the
modules it covers. An entry with `id` reuses that existing record instead.

The uncovered methods come from the exported test itself
(INTENT_REQUIRE_METHODS=true node --test .code-factory/intent.test.mjs), so
this never disagrees with CI; paths in .code-factory/intentignore are not
listed. The anchor is `<comment> @intent:ID <title>` with the record's title,
indented like the method, above its Python decorators. Methods that already
carry an anchor are left alone. Afterwards record the drift hashes:

    node .code-factory/tool/dist/cli.js ack-drift INT-0017 .
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST = ROOT / ".code-factory" / "intent.test.mjs"
INTENTS = ROOT / ".code-factory" / "intents"
MISSING = re.compile(r"^\s+(?P<file>[^\s:]+):(?P<line>\d+) method '(?P<name>[^']+)' \((?P<lang>\w+)\) is missing")
COMMENT = {"python": "#"}


def uncovered() -> dict[str, list[tuple[int, str, str]]]:
    env = dict(os.environ, INTENT_REQUIRE_METHODS="true")
    env.pop("NODE_TEST_CONTEXT", None)
    out = subprocess.run(["node", "--test", str(TEST)], cwd=ROOT, env=env, capture_output=True, text=True).stdout
    found: dict[str, set[tuple[int, str, str]]] = defaultdict(set)
    for line in out.splitlines():
        m = MISSING.match(line)
        if m:
            found[m["file"]].add((int(m["line"]), m["name"], m["lang"]))
    return {f: sorted(v) for f, v in found.items()}


def title_of(intent_id: str) -> str:
    path = INTENTS / f"{intent_id}.yaml"
    if not path.exists():
        sys.exit(f"no record {path}")
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("title:"):
            return line.split(":", 1)[1].strip().strip("\"'")
    sys.exit(f"{path} has no title")


def anchor_file(rel: str, methods: list[tuple[int, str, str]], intent_id: str, title: str) -> int:
    path = ROOT / rel
    lines = path.read_text(encoding="utf-8").split("\n")
    # bottom-up, so earlier line numbers stay valid
    for line_no, _name, lang in sorted(methods, reverse=True):
        at = line_no - 1
        indent = re.match(r"\s*", lines[at]).group(0)
        if lang == "python":
            # above single-line decorators (a multi-line one keeps it below)
            while at > 0 and lines[at - 1].strip().startswith("@") \
                    and re.match(r"\s*", lines[at - 1]).group(0) == indent and _decorator_complete(lines[at - 1]):
                at -= 1
        mark = COMMENT.get(lang, "//")
        lines.insert(at, f"{indent}{mark} @intent:{intent_id} {title}")
    path.write_text("\n".join(lines), encoding="utf-8")
    return len(methods)


def next_id() -> int:
    nums = [int(p.stem.split("-")[1]) for p in INTENTS.glob("INT-*.yaml")]
    return max(nums, default=0) + 1


def write_record(entry: dict, intent_id: str, lang: str) -> None:
    import datetime
    import yaml

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    record = {
        "schemaVersion": 1,
        "id": intent_id,
        "title": entry["title"],
        "status": "ACTIVE",
        "language": lang,
        "framework": entry.get("framework", "fastapi" if lang == "python" else "vue"),
        "layer": entry.get("layer", "service"),
        "symbolName": entry.get("symbolName"),
        "symbolKind": entry.get("symbolKind", "module"),
        "reason": entry["reason"],
        "whyThisWorkedBest": entry["why"],
        "alternativesRejected": entry.get("alternatives", []),
        "lessonsLearned": entry.get("lessons", []),
        "invariants": entry.get("invariants", []),
        "tags": entry.get("tags", []),
        "linkedIssueId": None,
        "createdAt": now,
        "updatedAt": now,
        "anchorHashes": {},
    }
    text = yaml.safe_dump(record, sort_keys=False, allow_unicode=True, width=4096)
    (INTENTS / f"{intent_id}.yaml").write_text(text, encoding="utf-8")


def new_from_spec(spec_path: str) -> None:
    import yaml

    entries = yaml.safe_load(Path(spec_path).read_text(encoding="utf-8"))
    listed = [f for entry in entries for f in entry["files"]]
    missing = [f for f in listed if not (ROOT / f).is_file()]
    twice = sorted({f for f in listed if listed.count(f) > 1})
    if missing or twice:
        sys.exit(f"nothing written; missing: {missing}, listed twice: {twice}")
    found = uncovered()
    n = next_id()
    used = []
    for entry in entries:
        files = entry["files"]
        if "id" in entry:
            intent_id = entry["id"]
        else:
            intent_id = f"INT-{n:04d}"
            n += 1
            lang = "python" if files[0].endswith(".py") else "typescript"
            write_record(entry, intent_id, lang)
        title = title_of(intent_id)
        count = sum(anchor_file(f, found[f], intent_id, title) for f in files if f in found)
        used.append(intent_id)
        print(f"{intent_id}: {count:3d} anchors  {entry.get('title') or title}")
    cli = ROOT / ".code-factory" / "tool" / "dist" / "cli.js"
    for intent_id in used:
        subprocess.run(["node", str(cli), "ack-drift", intent_id, "."], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL)


def _decorator_complete(line: str) -> bool:
    return line.count("(") == line.count(")")


def main(argv: list[str]) -> None:
    if len(argv) >= 1 and argv[0] == "report":
        prefix = argv[1] if len(argv) > 1 else ""
        found = {f: m for f, m in uncovered().items() if f.startswith(prefix)}
        for f in sorted(found, key=lambda f: (-len(found[f]), f)):
            print(f"{len(found[f]):4d}  {f}")
        print(f"{sum(len(m) for m in found.values())} methods in {len(found)} files")
        return
    if len(argv) >= 3 and argv[0] == "add":
        intent_id, files = argv[1], argv[2:]
        title = title_of(intent_id)
        found = uncovered()
        total = 0
        for rel in files:
            rel = os.path.relpath(Path(rel).resolve(), ROOT)
            if rel in found:
                total += anchor_file(rel, found[rel], intent_id, title)
        print(f"{intent_id}: {total} anchors in {len(files)} files")
        return
    if len(argv) == 2 and argv[0] == "new":
        new_from_spec(argv[1])
        return
    print(__doc__)
    sys.exit(2)


if __name__ == "__main__":
    main(sys.argv[1:])
