#!/usr/bin/env python3
"""Maintain the script-only drama compliance master and its runtime projections.

Commands:
  build  --runtime-root REFERENCES --legacy RULES_JSON --out MASTER_JSON
  apply  --patch PATCH_JSON [--master MASTER_JSON]
  emit   [--master MASTER_JSON] [--runtime-root REFERENCES]
  check  [--master MASTER_JSON] [--runtime-root REFERENCES]

Defaults resolve inside this skill package, so the commands work from any
working directory after installation:
  master       <skill>/maintenance/rules-master.json
  runtime root <skill>/references

The master is maintenance-only and lives in <skill>/maintenance; it is never
loaded during script review. Runtime Markdown files are generated from the
master; checklists are validated as routers but remain human-curated trigger
documents.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

RULE_ID_RE = r"R-(?:SV|DY|MP|REG)-\d{3}"
RULE_HEADING_RE = re.compile(rf"^###\s+({RULE_ID_RE})\s*$", re.M)
RULE_ID_IN_TEXT_RE = re.compile(
    r"R-(SV|DY|MP|REG)-(\d{3})(?:[\s`]*[～~][\s`]*(?:R-(?:SV|DY|MP|REG)-)?(\d{3}))?"
)
DATE_RE = re.compile(r"20\d{2}-\d{2}-\d{2}")

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MASTER = SKILL_ROOT / "maintenance" / "rules-master.json"
DEFAULT_RUNTIME_ROOT = SKILL_ROOT / "references"


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def source_id_for(document: str, clause_or_date: str) -> str:
    if "网络短视频内容审核标准细则" in document:
        return "SV-2021"
    if "抖音官方短剧创作建议" in document:
        return "DY-20260407"
    if "霸总" in document:
        return "MP-BAZONG-20241122"
    if "中老年" in document:
        return "MP-MIDDLE-AGE-20241031"
    if "抗战" in document:
        return "MP-WAR-20250721"
    if "爽" in document and "有度" in document:
        return "MP-SHUANG-20250312"
    if "AI" in document and "魔改" in document:
        if "2025-12-31" in clause_or_date or "专项治理" in document:
            return "MP-AI-MAGIC-20251231"
        return "MP-AI-MAGIC-20241207"
    if "不良动画" in document:
        return "MP-ANIMATION-20251109"
    safe = re.sub(r"[^A-Za-z0-9]+", "-", document).strip("-").upper()
    return f"DOC-{safe or 'UNKNOWN'}"


def source_url_for(source_id: str) -> str | None:
    return {
        "DY-20260407": "https://support.oceanengine.com/support/content/207462 ; https://support.oceanengine.com/support/content/207461",
        "MP-BAZONG-20241122": "https://www.cnsa.cn/art/2024/11/26/art_1955_46047.html",
        "MP-AI-MAGIC-20241207": "https://www.nrta.gov.cn/art/2024/12/10/art_3731_69779.html",
        "MP-ANIMATION-20251109": "https://news.cnr.cn/native/gd/kx/20251109/t20251109_527424483.shtml",
        "MP-AI-MAGIC-20251231": "https://www.nrta.gov.cn/art/2025/12/31/art_114_72205.html",
    }.get(source_id)


def issuer_for(document: str) -> str | None:
    if "网络短视频内容审核标准细则" in document:
        return "中国网络视听节目服务协会"
    if "抖音" in document:
        return "抖音/红果"
    if document.startswith("《管理提示") or "广电总局" in document or "管理提示" in document:
        return "国家广播电视总局网络视听节目管理司"
    return None


def parse_rule_block(block: str, source_file: str, order: int) -> dict[str, Any]:
    lines = block.splitlines()
    match = re.match(rf"^###\s+({RULE_ID_RE})\s*$", lines[0])
    if not match:
        raise ValueError(f"Invalid rule heading in {source_file}: {lines[0]}")
    rule_id = match.group(1)
    i = 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    sources: list[str] = []
    while i < len(lines):
        if lines[i].startswith("来源："):
            sources.append(lines[i].removeprefix("来源：").strip())
            i += 1
            while i < len(lines) and not lines[i].strip():
                i += 1
            continue
        break
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines):
        raise ValueError(f"Missing rule title: {rule_id}")
    title = lines[i].strip()
    i += 1
    body: list[str] = []
    judgment: list[str] = []
    in_judgment = False
    while i < len(lines):
        line = lines[i]
        if line.strip() == "判断：":
            in_judgment = True
        elif in_judgment:
            judgment.append(line)
        else:
            body.append(line)
        i += 1
    while body and not body[0].strip():
        body.pop(0)
    while body and not body[-1].strip():
        body.pop()
    while judgment and not judgment[0].strip():
        judgment.pop(0)
    while judgment and not judgment[-1].strip():
        judgment.pop()
    return {
        "rule_id": rule_id,
        "title": title,
        "body": body,
        "judgment": judgment,
        "source_displays": sources,
        "runtime": [{"file": source_file, "order": order}],
    }


def parse_runtime_file(path: Path, runtime_root: Path) -> tuple[str, list[dict[str, Any]]]:
    text = path.read_text(encoding="utf-8")
    matches = list(RULE_HEADING_RE.finditer(text))
    if not matches:
        return text, []
    header = text[: matches[0].start()].rstrip() + "\n"
    rules = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        rel = path.relative_to(runtime_root).as_posix()
        rules.append(parse_rule_block(text[match.start() : end].strip(), rel, index))
    return header, rules


def make_source(display: str, legacy_rule: dict[str, Any] | None) -> dict[str, Any]:
    legacy_source = (legacy_rule or {}).get("source") or {}
    document = legacy_source.get("source_file_or_url") or display.split("（", 1)[0]
    clause = legacy_source.get("source_clause_or_date") or ""
    if not clause:
        tail = display.removeprefix(document).strip()
        clause = tail.strip("（）") if tail else ""
    source_id = source_id_for(document, clause)
    published = DATE_RE.search(clause)
    return {
        "source_id": source_id,
        "document": document,
        "issuer": issuer_for(document),
        "clause_or_date": clause,
        "published_at": published.group(0) if published else None,
        "effective_at": None,
        "url": source_url_for(source_id),
        "retrieved_at": "2026-11-30",
        "verification": "legacy_source_metadata_and_runtime_text",
        "original_text": ((legacy_rule or {}).get("content") or {}).get("prohibited_or_required") or "",
        "display": display,
    }


def build_master(runtime_root: Path, legacy_path: Path, out: Path) -> None:
    legacy_rules = read_json(legacy_path)["rules"]
    legacy_by_id = {r["rule_id"]: r for r in legacy_rules}
    archived_path = runtime_root / "non-script-rules.md"
    archived_ids = (
        set(RULE_HEADING_RE.findall(archived_path.read_text(encoding="utf-8")))
        if archived_path.is_file()
        else set()
    )

    merged: dict[str, dict[str, Any]] = {}
    for folder in ("series", "rules"):
        for path in sorted((runtime_root / folder).glob("*.md")):
            _, rules = parse_runtime_file(path, runtime_root)
            for parsed in rules:
                rule_id = parsed["rule_id"]
                if rule_id in archived_ids:
                    continue
                legacy = legacy_by_id.get(rule_id)
                sources = [
                    make_source(display, legacy)
                    for display in parsed.pop("source_displays")
                ]
                parsed["sources"] = sources
                parsed["status"] = "active"
                parsed["maintenance"] = {
                    "last_action": "baseline_import",
                    "notes": [],
                    "history": [
                        {
                            "date": "2026-11-30",
                            "action": "baseline_import",
                            "detail": "Imported from existing runtime detail files without renumbering.",
                        }
                    ],
                }
                if legacy:
                    parsed["legacy_category"] = legacy.get("category") or {}
                if rule_id not in merged:
                    merged[rule_id] = parsed
                else:
                    existing = merged[rule_id]
                    for field in ("title", "body", "judgment"):
                        if existing[field] != parsed[field]:
                            raise ValueError(f"Cross-layer content mismatch for {rule_id}: {field}")
                    existing["runtime"].extend(parsed["runtime"])

    rules = sorted(merged.values(), key=lambda r: r["rule_id"])
    if len(rules) == 0:
        raise ValueError("No script rules found in runtime references")
    master = {
        "schema_version": 1,
        "library": "drama-script-review",
        "scope": "script_only",
        "updated_at": "2026-11-30",
        "baseline": {
            "date": "2026-11-30",
            "rule_count": len(rules),
            "archived_non_script_count": len(archived_ids),
            "note": "Existing rule IDs are stable; non-script content is excluded.",
        },
        "rules": rules,
    }
    write_json(out, master)
    print(json.dumps({"ok": True, "master": str(out), "rule_count": len(rules)}, ensure_ascii=False))


def source_key(source: dict[str, Any]) -> tuple[str, str]:
    return source.get("source_id", ""), source.get("clause_or_date", "")


def apply_patch(master_path: Path, patch_path: Path) -> None:
    master = read_json(master_path)
    patch = read_json(patch_path)
    rules = {r["rule_id"]: r for r in master["rules"]}
    patch_sources = patch.get("sources", {})
    counts: dict[str, int] = defaultdict(int)

    def resolve_sources(action: dict[str, Any], rule: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        if "source" in action:
            return [action["source"]]
        source_ids = action.get("source_ids") or ([action["source_id"]] if "source_id" in action else [])
        if rule is not None and not source_ids:
            source_ids = rule.pop("source_ids", [])
        try:
            return [patch_sources[source_id] for source_id in source_ids]
        except KeyError as exc:
            raise ValueError(f"Unknown patch source: {exc.args[0]}") from exc

    for action in patch["actions"]:
        op = action["op"]
        if op == "attach_source":
            source = resolve_sources(action)[0]
            for rule_id in action["rule_ids"]:
                if rule_id not in rules:
                    raise ValueError(f"Unknown rule in attach_source: {rule_id}")
                target = rules[rule_id]
                if source_key(source) not in {source_key(s) for s in target["sources"]}:
                    target["sources"].append(source)
                target["maintenance"]["history"].append(
                    {"date": patch["date"], "action": op, "source_id": source["source_id"]}
                )
                target["maintenance"]["last_action"] = op
                counts[op] += 1
        elif op == "update_rule":
            rule_id = action["rule_id"]
            if rule_id not in rules:
                raise ValueError(f"Unknown rule in update_rule: {rule_id}")
            target = rules[rule_id]
            for field in ("title",):
                if field in action:
                    target[field] = action[field]
            for field in ("append_body", "append_judgment"):
                target_field = "body" if field == "append_body" else "judgment"
                for line in action.get(field, []):
                    if line not in target[target_field]:
                        if target_field == "body" and target[target_field]:
                            target[target_field].append("")
                        target[target_field].append(line)
            for placement in action.get("add_runtime", []):
                if placement not in target["runtime"]:
                    target["runtime"].append(placement)
            target["maintenance"]["history"].append(
                {
                    "date": patch["date"],
                    "action": op,
                    "detail": action.get("detail", ""),
                }
            )
            target["maintenance"]["last_action"] = op
            counts[op] += 1
        elif op == "update_sources":
            source_ids = set(action["source_ids"])
            updates = action["set"]
            changed = 0
            for target in rules.values():
                matched = False
                for source in target["sources"]:
                    if source["source_id"] in source_ids:
                        source.update(updates)
                        matched = True
                        changed += 1
                if matched:
                    target["maintenance"]["history"].append(
                        {"date": patch["date"], "action": op, "source_ids": sorted(source_ids), "set": updates}
                    )
                    target["maintenance"]["last_action"] = op
            missing = source_ids - {
                source["source_id"] for target in rules.values() for source in target["sources"]
            }
            if missing:
                raise ValueError(f"Unknown sources in update_sources: {sorted(missing)}")
            counts[op] += changed
        elif op == "add_rule":
            rule = action["rule"]
            rule_id = rule["rule_id"]
            if rule_id in rules:
                raise ValueError(f"Rule already exists: {rule_id}")
            rule["sources"] = resolve_sources(action, rule)
            rule.setdefault("status", "active")
            rule.setdefault("maintenance", {"last_action": "add", "notes": [], "history": []})
            rule["maintenance"]["history"].append(
                {"date": patch["date"], "action": "add", "detail": action.get("detail", "")}
            )
            master["rules"].append(rule)
            rules[rule_id] = rule
            counts[op] += 1
        else:
            raise ValueError(f"Unsupported patch operation: {op}")

    master["rules"].sort(key=lambda r: r["rule_id"])
    master["updated_at"] = patch["date"]
    master.setdefault("applied_patches", []).append(
        {"patch_id": patch["patch_id"], "date": patch["date"], "counts": dict(counts)}
    )
    write_json(master_path, master)
    print(json.dumps({"ok": True, "rule_count": len(master["rules"]), "actions": dict(counts)}, ensure_ascii=False))


def render_rule(rule: dict[str, Any]) -> str:
    lines = [f"### {rule['rule_id']}", ""]
    for source in rule["sources"]:
        lines.append(f"来源：{source.get('display') or source['document']}")
        lines.append("")
    lines.append(rule["title"])
    lines.append("")
    lines.extend(rule.get("body") or [])
    if rule.get("judgment"):
        lines.append("")
        lines.append("判断：")
        lines.extend(rule["judgment"])
    return "\n".join(lines).rstrip() + "\n"


def expected_runtime(master: dict[str, Any], runtime_root: Path) -> dict[Path, str]:
    placements: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for rule in master["rules"]:
        if rule.get("status") != "active":
            continue
        for placement in rule.get("runtime", []):
            placements[placement["file"]].append((placement["order"], rule))
    expected: dict[Path, str] = {}
    for rel, items in placements.items():
        path = runtime_root / rel
        current = path.read_text(encoding="utf-8")
        first = RULE_HEADING_RE.search(current)
        if not first:
            raise ValueError(f"No existing header/rules in {rel}")
        header = current[: first.start()].rstrip() + "\n"
        chunks = [header]
        for _, rule in sorted(items, key=lambda pair: pair[0]):
            chunks.append(render_rule(rule))
        expected[path] = "\n".join(chunks).rstrip() + "\n"
    return expected


def emit_runtime(master_path: Path, runtime_root: Path) -> None:
    master = read_json(master_path)
    expected = expected_runtime(master, runtime_root)
    changed = []
    for path, text in expected.items():
        if path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed.append(path.relative_to(runtime_root).as_posix())
    print(json.dumps({"ok": True, "changed_files": changed}, ensure_ascii=False))


def expand_rule_ids(text: str) -> set[str]:
    ids: set[str] = set()
    for match in RULE_ID_IN_TEXT_RE.finditer(text):
        prefix, start, end = match.groups()
        start_num = int(start)
        end_num = int(end) if end else start_num
        if end_num < start_num or end_num - start_num > 300:
            raise ValueError(f"Invalid rule range in checklist: {match.group(0)}")
        for num in range(start_num, end_num + 1):
            ids.add(f"R-{prefix}-{num:03d}")
    return ids


def checklist_section(text: str, code: str) -> str:
    match = re.search(rf"^###\s+{re.escape(code)}\b.*$", text, re.M)
    if not match:
        raise ValueError(f"Checklist section not found: {code}")
    next_heading = re.search(r"^###\s+", text[match.end() :], re.M)
    end = match.end() + next_heading.start() if next_heading else len(text)
    return text[match.start() : end]


def check_library(master_path: Path, runtime_root: Path) -> int:
    master = read_json(master_path)
    errors: list[str] = []
    master_rules = {r["rule_id"]: r for r in master["rules"] if r.get("status") == "active"}
    if len(master_rules) != len([r for r in master["rules"] if r.get("status") == "active"]):
        errors.append("Duplicate rule IDs in master")
    for rule_id, rule in master_rules.items():
        if not rule.get("sources"):
            errors.append(f"{rule_id}: no sources")
        for source in rule.get("sources", []):
            if not source.get("document") or not source.get("original_text"):
                errors.append(f"{rule_id}: source lacks document or original_text")
        if not rule.get("runtime"):
            errors.append(f"{rule_id}: active rule has no runtime placement")

    runtime_rules: dict[str, dict[str, Any]] = {}
    for folder in ("series", "rules"):
        for path in sorted((runtime_root / folder).glob("*.md")):
            _, rules = parse_runtime_file(path, runtime_root)
            seen_here: set[str] = set()
            for rule in rules:
                rule_id = rule["rule_id"]
                if rule_id in seen_here:
                    errors.append(f"Duplicate {rule_id} in {path.name}")
                seen_here.add(rule_id)
                if rule_id in runtime_rules:
                    previous = runtime_rules[rule_id]
                    for field in ("title", "body", "judgment"):
                        if previous[field] != rule[field]:
                            errors.append(f"Cross-layer mismatch for {rule_id}: {field}")
                else:
                    runtime_rules[rule_id] = rule
    if set(runtime_rules) != set(master_rules):
        errors.append(
            f"Master/runtime IDs differ: missing_runtime={sorted(set(master_rules)-set(runtime_rules))}, "
            f"unexpected_runtime={sorted(set(runtime_rules)-set(master_rules))}"
        )

    for path, expected in expected_runtime(master, runtime_root).items():
        if path.read_text(encoding="utf-8") != expected:
            errors.append(f"Runtime file not synchronized: {path.relative_to(runtime_root).as_posix()}")

    archived_path = runtime_root / "non-script-rules.md"
    archived_ids = (
        set(RULE_HEADING_RE.findall(archived_path.read_text(encoding="utf-8")))
        if archived_path.is_file()
        else set()
    )
    overlap = archived_ids & set(master_rules)
    if overlap:
        errors.append(f"Non-script rules leaked into master: {sorted(overlap)}")

    registry_path = master_path.parent / "source-registry.json"
    if registry_path.is_file():
        registry = read_json(registry_path)
        registered_ids = {
            source_id
            for document in registry.get("documents", [])
            for source_id in document.get("source_ids", [])
        }
        used_ids = {
            source["source_id"]
            for rule in master_rules.values()
            for source in rule.get("sources", [])
        }
        if used_ids - registered_ids:
            errors.append(f"Sources missing from registry: {sorted(used_ids - registered_ids)}")

    for checklist_name, folder in (("series-checklist.md", "series"), ("short-checklist.md", "rules")):
        text = (runtime_root / checklist_name).read_text(encoding="utf-8")
        for rule in master_rules.values():
            for placement in rule["runtime"]:
                rel = placement["file"]
                if not rel.startswith(folder + "/"):
                    continue
                code = Path(rel).stem
                section = checklist_section(text, code)
                if rule["rule_id"] not in expand_rule_ids(section):
                    errors.append(f"{rule['rule_id']} not routed by {checklist_name}#{code}")

    counts = {
        "master_rules": len(master_rules),
        "runtime_rules_unique": len(runtime_rules),
        "series_placements": sum(
            len([p for p in r["runtime"] if p["file"].startswith("series/")])
            for r in master_rules.values()
        ),
        "episode_placements": sum(
            len([p for p in r["runtime"] if p["file"].startswith("rules/")])
            for r in master_rules.values()
        ),
    }
    print(json.dumps({"ok": not errors, "counts": counts, "errors": errors}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build")
    build.add_argument("--runtime-root", type=Path, required=True)
    build.add_argument("--legacy", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)

    apply = sub.add_parser("apply")
    apply.add_argument("--master", type=Path, default=DEFAULT_MASTER)
    apply.add_argument("--patch", type=Path, required=True)

    emit = sub.add_parser("emit")
    emit.add_argument("--master", type=Path, default=DEFAULT_MASTER)
    emit.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME_ROOT)

    check = sub.add_parser("check")
    check.add_argument("--master", type=Path, default=DEFAULT_MASTER)
    check.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME_ROOT)

    args = parser.parse_args()
    if args.command == "build":
        build_master(args.runtime_root, args.legacy, args.out)
        return 0
    if args.command == "apply":
        apply_patch(args.master, args.patch)
        return 0
    if args.command == "emit":
        emit_runtime(args.master, args.runtime_root)
        return 0
    if args.command == "check":
        return check_library(args.master, args.runtime_root)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
