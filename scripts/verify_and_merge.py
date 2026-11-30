#!/usr/bin/env python3
"""Deterministic verification ring and report merger for drama-script-review.

Reads:
  - <work_dir>/manifest.json        (from split_script.py)
  - <work_dir>/meta.md              (optional)
  - <work_dir>/episodes/E*.md       (verbatim episode slices)
  - <work_dir>/reviews/series.json  (Step 1 whole-series findings)
  - <work_dir>/reviews/E*.json      (Step 2 per-episode findings)

Validates (narrow-bridge checks):
  1. Progress completeness against manifest.json (writes <work_dir>/progress.json).
  2. Required fields (episode, quote, rule, why) on every finding; series.json also needs a non-empty `summary`.
  3. Verbatim quote check against actual script text (rejects skeleton paraphrases / fabrications).
  4. Rule ID validity against active series/W01..W09 and rules/S01..S16 (rejects unknown IDs).
  5. Forbidden severity labels ("必须改", "建议改", "无法判断").

If all checks pass, deduplicates cross-layer identical quotes and writes
<work_dir>/report.md (full report) and <work_dir>/report-brief.md (chat-facing summary).

Division of labour in the report (scheme 3):
  - Script fills: overview numbers, locating source file, verbatim quote, rule source lines and
    rule original text (copied from references/series|rules/*.md by rule ID).
  - AI writes only: per-finding `why` (one short sentence) and series-level `summary`.
  - `notes` in series.json = scope declaration only (one short line); `notes` in E*.json and
    `remarks` in any file = review remarks; `pending` (any file) = items to be verified.
    None of them are findings.

Usage:
  python verify_and_merge.py <work_dir> [--rules-root <references_dir>] [--allow-partial]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple


RULE_HEADING_RE = re.compile(r"^###\s+(R-(?:SV|DY|MP|REG)-\d{3})\s*$", re.MULTILINE)
W01_CHECK_RE = re.compile(r"^-\s+(.+？)\s*$", re.MULTILINE)
LINE_PREFIX_RE = re.compile(r"(?m)^\s*\d+\|")
FORBIDDEN_LABELS = ("必须改", "建议改", "无法判断")
RULE_HEADING_LINE_RE = re.compile(r"^###\s+(R-(?:SV|DY|MP|REG)-\d{3})\s*$")
ANY_HEADING_RE = re.compile(r"^#{1,3}\s")
WHY_WARN_LEN = 60


def normalize_for_match(text: str) -> str:
    """Normalize whitespace and optional dump line prefixes without altering characters."""
    cleaned = LINE_PREFIX_RE.sub("", text)
    return re.sub(r"\s+", "", cleaned)


def load_rule_sets(references_dir: Path) -> Tuple[Set[str], Set[str]]:
    """Load valid rule IDs from active series/ and rules/ files."""
    series_rules: Set[str] = set()
    episode_rules: Set[str] = set()

    series_dir = references_dir / "series"
    rules_dir = references_dir / "rules"

    if not series_dir.is_dir() or not rules_dir.is_dir():
        raise FileNotFoundError(f"Invalid references directory: {references_dir}")

    for p in sorted(series_dir.glob("W*.md")):
        txt = p.read_text(encoding="utf-8")
        series_rules.update(RULE_HEADING_RE.findall(txt))
        if p.name == "W01.md":
            series_rules.update(m.strip() for m in W01_CHECK_RE.findall(txt))

    for p in sorted(rules_dir.glob("S*.md")):
        txt = p.read_text(encoding="utf-8")
        episode_rules.update(RULE_HEADING_RE.findall(txt))

    return series_rules, episode_rules


def load_rule_blocks(references_dir: Path) -> Dict[str, dict]:
    """Parse every rule into {title, sources[], body[], files[]} keyed by rule ID.

    W01 self-check questions are keyed by the question text itself.
    Rule source lines (`来源：...`) and the rule text are copied verbatim from the rule files.
    """
    blocks: Dict[str, dict] = {}
    for sub, pattern in (("series", "W*.md"), ("rules", "S*.md")):
        for p in sorted((references_dir / sub).glob(pattern)):
            stem = p.stem
            txt = p.read_text(encoding="utf-8")
            if stem == "W01":
                for q in W01_CHECK_RE.findall(txt):
                    q = q.strip()
                    entry = blocks.setdefault(q, {
                        "title": "全剧惩戒自检",
                        "sources": ["W01 全剧惩戒自检（references/series/W01.md）"],
                        "body": [q],
                        "files": [],
                    })
                    if stem not in entry["files"]:
                        entry["files"].append(stem)
            segments: List[Tuple[str, List[str]]] = []
            cur: Optional[Tuple[str, List[str]]] = None
            for line in txt.splitlines():
                m = RULE_HEADING_LINE_RE.match(line)
                if m:
                    cur = (m.group(1), [])
                    segments.append(cur)
                    continue
                if ANY_HEADING_RE.match(line):
                    cur = None
                    continue
                if cur is not None:
                    cur[1].append(line.rstrip())
            for rid, lines in segments:
                sources = [l.split("：", 1)[1].strip() for l in lines if l.startswith("来源：")]
                cleaned: List[str] = []
                for l in lines:
                    if l.startswith("来源："):
                        continue
                    if l.strip() == "" and (not cleaned or cleaned[-1] == ""):
                        continue
                    cleaned.append(l)
                while cleaned and cleaned[-1] == "":
                    cleaned.pop()
                title = cleaned[0] if (cleaned and not rid.startswith("R-SV")) else ""
                entry = blocks.setdefault(rid, {"title": title, "sources": sources, "body": cleaned, "files": []})
                if stem not in entry["files"]:
                    entry["files"].append(stem)
    return blocks


def drama_title(work_dir: Path) -> str:
    """Pick the drama title (text inside 《》) from the first lines of meta.md."""
    meta = work_dir / "meta.md"
    if meta.is_file():
        seen = 0
        for line in meta.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            m = re.search(r"《(.+?)》", line)
            if m:
                return m.group(1).strip()
            seen += 1
            if seen >= 5:
                break
    return "未提供剧名"


def render_hit(idx: int, rec: dict, blocks: Dict[str, dict]) -> List[str]:
    block = blocks.get(rec["rule"], {})
    is_question = not rec["rule"].startswith("R-")
    rule_label = "W01 全剧惩戒自检" if is_question else rec["rule"]
    title = block.get("title") or ""
    head = f"### {idx}. [{rec['episode']}] {rule_label}"
    if title and not is_question:
        head += f"（{title}）"
    out = [head, ""]
    if rec.get("layer") == "series" and rec.get("source"):
        out.append(f"- 定位来源：{rec['source']}")
    out.append(f"- 剧本引文：「{rec['quote']}」")
    out.append("- 规则来源：" + "；".join(block.get("sources") or ["（规则文件未标注来源）"]))
    out.append("- 规则原文：")
    for b in block.get("body") or [rec["rule"]]:
        out.append(("  > " + b) if b else "  >")
    out.append(f"- 命中依据：{rec['why']}")
    out.append("")
    return out


def load_source_texts(work_dir: Path, manifest: Optional[dict]) -> Dict[str, str]:
    """Load verbatim script texts keyed by relative path (e.g. 'meta.md', 'episodes/E01.md')."""
    texts: Dict[str, str] = {}
    meta_path = work_dir / "meta.md"
    if meta_path.is_file():
        texts["meta.md"] = normalize_for_match(meta_path.read_text(encoding="utf-8"))

    if manifest and manifest.get("episodes"):
        for ep in manifest["episodes"]:
            rel = ep["file"]
            p = work_dir / rel
            if p.is_file():
                texts[rel] = normalize_for_match(p.read_text(encoding="utf-8"))
    else:
        ep_dir = work_dir / "episodes"
        if ep_dir.is_dir():
            for p in sorted(ep_dir.glob("E*.md")):
                rel = f"episodes/{p.name}"
                texts[rel] = normalize_for_match(p.read_text(encoding="utf-8"))
    return texts


def quote_exists_in_sources(
    quote: str,
    source_file: Optional[str],
    default_file: Optional[str],
    norm_sources: Dict[str, str],
) -> Tuple[bool, str]:
    norm_q = normalize_for_match(quote)
    if not norm_q:
        return False, "Empty quote"

    target = source_file or default_file
    if target:
        rel = target.replace("\\", "/")
        if rel in norm_sources:
            if norm_q in norm_sources[rel]:
                return True, rel
            return False, f"Quote not found verbatim in {rel}"
        return False, f"Declared source_file does not exist: {rel}"

    # Series-level fallback: search meta.md and all episode files
    for rel, content in norm_sources.items():
        if norm_q in content:
            return True, rel
    return False, "Quote not found verbatim in meta.md or any episodes/E*.md"


def format_episode_label(ep_num: int) -> str:
    return f"第{ep_num}集"


def verify_and_merge(
    work_dir: Path,
    references_dir: Path,
    allow_partial: bool = False,
) -> dict:
    errors: List[dict] = []
    warnings: List[str] = []

    manifest_path = work_dir / "manifest.json"
    manifest = None
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        errors.append({"code": "MISSING_MANIFEST", "detail": "manifest.json not found in work_dir"})
        return {"ok": False, "errors": errors, "warnings": warnings}

    if manifest.get("episode_count", 0) == 0:
        errors.append({
            "code": "EMPTY_EPISODES",
            "detail": manifest.get("warning") or "manifest.json has 0 episodes",
        })
        return {"ok": False, "errors": errors, "warnings": warnings}

    series_rules, episode_rules = load_rule_sets(references_dir)
    blocks = load_rule_blocks(references_dir)
    norm_sources = load_source_texts(work_dir, manifest)

    reviews_dir = work_dir / "reviews"
    ep_entries = manifest.get("episodes", [])
    expected_ep_ids = [e["episode_id"] for e in ep_entries]
    ep_lookup = {e["episode_id"]: e for e in ep_entries}

    series_review_path = reviews_dir / "series.json"
    completed_eps: List[str] = []
    missing_eps: List[str] = []
    for ep_id in expected_ep_ids:
        if (reviews_dir / f"{ep_id}.json").is_file():
            completed_eps.append(ep_id)
        else:
            missing_eps.append(ep_id)

    progress = {
        "series_done": series_review_path.is_file(),
        "total_episodes": len(expected_ep_ids),
        "completed_episodes": completed_eps,
        "missing_episodes": missing_eps,
    }
    (work_dir / "progress.json").write_text(
        json.dumps(progress, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if not series_review_path.is_file():
        errors.append({"code": "MISSING_SERIES_REVIEW", "detail": "reviews/series.json is missing"})
    if missing_eps and not allow_partial:
        errors.append({
            "code": "MISSING_EPISODE_REVIEWS",
            "detail": f"Missing episode review files: {', '.join(missing_eps)}",
            "missing": missing_eps,
        })

    # Collect and validate findings
    series_findings: List[dict] = []
    episode_findings: List[Tuple[int, dict]] = []
    scope_notes: List[str] = []
    review_notes: List[Tuple[str, str]] = []
    pending: List[Tuple[str, str]] = []
    series_summary: List[str] = []
    selected_series: Set[str] = set()
    selected_ep: Set[str] = set()

    def check_forbidden(text: str, location: str) -> None:
        for word in FORBIDDEN_LABELS:
            if word in text:
                errors.append({
                    "code": "FORBIDDEN_LABEL",
                    "location": location,
                    "detail": f"Forbidden severity label '{word}' found in output",
                })

    def validate_review_file(path: Path, is_series: bool, ep_meta: Optional[dict] = None) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append({"code": "INVALID_JSON", "file": path.name, "detail": str(exc)})
            return

        label = "全剧" if is_series else (format_episode_label(ep_meta["episode_num"]) if ep_meta else path.stem)
        sel = data.get("selected_categories") or []
        if isinstance(sel, list):
            (selected_series if is_series else selected_ep).update(str(s) for s in sel)

        notes = data.get("notes") or []
        if isinstance(notes, list):
            for n in notes:
                if isinstance(n, str) and n.strip():
                    text = n.strip()
                    check_forbidden(text, f"{path.name}:notes")
                    if is_series:
                        if text not in scope_notes:
                            scope_notes.append(text)
                    else:
                        review_notes.append((label, text))
        remarks = data.get("remarks") or []
        if isinstance(remarks, list):
            for n in remarks:
                if isinstance(n, str) and n.strip():
                    check_forbidden(n.strip(), f"{path.name}:remarks")
                    review_notes.append((label, n.strip()))
        pend = data.get("pending") or []
        if isinstance(pend, list):
            for n in pend:
                if isinstance(n, str) and n.strip():
                    check_forbidden(n.strip(), f"{path.name}:pending")
                    pending.append((label, n.strip()))
        if is_series:
            summary_val = str(data.get("summary") or "").strip()
            if not summary_val:
                errors.append({
                    "code": "MISSING_SUMMARY",
                    "file": path.name,
                    "detail": "series.json needs a non-empty 'summary' (1-2 sentences describing the main problem types)",
                })
            else:
                check_forbidden(summary_val, f"{path.name}:summary")
                series_summary.append(summary_val)

        findings = data.get("findings")
        if not isinstance(findings, list):
            errors.append({"code": "INVALID_SCHEMA", "file": path.name, "detail": "'findings' must be a list"})
            return

        default_src = None if is_series else (ep_meta["file"] if ep_meta else None)
        expected_ep_label = "全剧" if is_series else (format_episode_label(ep_meta["episode_num"]) if ep_meta else "")
        allowed_rules = series_rules if is_series else episode_rules

        for idx, item in enumerate(findings):
            loc = f"{path.name}#finding[{idx}]"
            if not isinstance(item, dict):
                errors.append({"code": "INVALID_FINDING", "location": loc, "detail": "Finding must be an object"})
                continue

            ep_val = str(item.get("episode", "")).strip()
            quote_val = str(item.get("quote", "")).strip()
            rule_val = str(item.get("rule", "")).strip()
            src_val = item.get("source_file")
            src_val = str(src_val).strip() if src_val else None
            why_val = str(item.get("why", "")).strip()

            if not ep_val or not quote_val or not rule_val or not why_val:
                errors.append({
                    "code": "MISSING_REQUIRED_FIELD",
                    "location": loc,
                    "detail": "Fields 'episode', 'quote', 'rule' and 'why' are all required and non-empty",
                })
                continue

            check_forbidden(f"{ep_val} {quote_val} {rule_val} {why_val}", loc)
            if len(why_val) > WHY_WARN_LEN:
                warnings.append(f"{loc}: 'why' is longer than {WHY_WARN_LEN} chars; keep it to one short sentence")

            if is_series and ep_val != "全剧":
                errors.append({
                    "code": "WRONG_SERIES_EPISODE_LABEL",
                    "location": loc,
                    "detail": f"Whole-series finding must use '全剧' in episode, got '{ep_val}'",
                })

            if rule_val not in allowed_rules:
                layer = "series/W01..W09" if is_series else "rules/S01..S16"
                errors.append({
                    "code": "INVALID_RULE_ID",
                    "location": loc,
                    "detail": f"Rule '{rule_val}' is not in active {layer}",
                })

            ok_quote, quote_info = quote_exists_in_sources(quote_val, src_val, default_src, norm_sources)
            if not ok_quote:
                errors.append({
                    "code": "QUOTE_NOT_FOUND",
                    "location": loc,
                    "detail": quote_info,
                    "quote_preview": quote_val[:60],
                })

            record = {
                "episode": ep_val if ep_val else expected_ep_label,
                "quote": quote_val,
                "rule": rule_val,
                "why": why_val,
                "source": quote_info if ok_quote else (src_val or ""),
                "layer": "series" if is_series else "episode",
                "norm_quote": normalize_for_match(quote_val),
            }
            if is_series:
                series_findings.append(record)
            else:
                ep_num = ep_meta["episode_num"] if ep_meta else 0
                episode_findings.append((ep_num, record))

    if series_review_path.is_file():
        validate_review_file(series_review_path, is_series=True)

    for ep_id in completed_eps:
        validate_review_file(reviews_dir / f"{ep_id}.json", is_series=False, ep_meta=ep_lookup[ep_id])

    if errors:
        return {
            "ok": False,
            "progress": progress,
            "error_count": len(errors),
            "errors": errors,
            "warnings": warnings,
        }

    # Merge and deduplicate identical (rule, norm_quote) across layers while preserving distinct evidence
    episode_findings.sort(key=lambda pair: pair[0])
    merged: List[dict] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    dedup_count = 0

    for rec in series_findings + [r for _, r in episode_findings]:
        key = (rec["rule"], rec["norm_quote"])
        if key in seen_pairs:
            dedup_count += 1
            continue
        seen_pairs.add(key)
        merged.append(rec)

    series_hits = [r for r in merged if r["layer"] == "series"]
    ep_hits = [r for r in merged if r["layer"] == "episode"]

    def hit_categories(recs: List[dict], prefix: str) -> str:
        cats: Set[str] = set()
        for r in recs:
            for f in blocks.get(r["rule"], {}).get("files", []):
                if f.startswith(prefix):
                    cats.add(f)
        return "、".join(sorted(cats)) or "无"

    ep_labels: List[str] = []
    for r in ep_hits:
        if r["episode"] not in ep_labels:
            ep_labels.append(r["episode"])
    ep_text = "、".join(ep_labels) if ep_labels else "无单集命中"
    nums = sorted(ep_lookup[e]["episode_num"] for e in completed_eps)
    review_range = f"第 {nums[0]}–{nums[-1]} 集（共 {len(nums)} 集）" if nums else "无"
    opened_series = "、".join(sorted(selected_series)) or "无"
    opened_ep = "、".join(sorted(selected_ep)) or "无"
    summary_text = " ".join(series_summary)
    scope_line = "> 审查范围：" + "；".join(scope_notes) if scope_notes else ""

    lines: List[str] = [f"# 短剧剧本合规审查报告：《{drama_title(work_dir)}》", ""]
    if scope_line:
        lines += [scope_line, ""]
    lines += [
        "## 审查概览",
        "",
        f"- 审查范围：{review_range}",
        f"- 命中总数：{len(merged)} 条",
        f"- 全剧骨架层：{len(series_hits)} 条",
        f"- 单集正文层：{len(ep_hits)} 条",
        f"- 涉及集数：{ep_text}",
        f"- 涉及分类：全剧 {hit_categories(series_hits, 'W')}；单集 {hit_categories(ep_hits, 'S')}",
        f"- 已打开核对的分类：全剧 {opened_series}；单集 {opened_ep}",
        "",
        "## 审查结论",
        "",
        summary_text,
        "",
    ]
    if not merged:
        lines += ["## 命中明细", "", "无", ""]
    else:
        idx = 0
        for heading, hits in (("## 全剧骨架命中", series_hits), ("## 单集正文命中", ep_hits)):
            lines += [heading, ""]
            if not hits:
                lines += ["无", ""]
            for rec in hits:
                idx += 1
                lines += render_hit(idx, rec, blocks)
    if pending:
        lines += ["## 待核事项", ""]
        lines += [f"- [{lab}] {txt}" for lab, txt in pending]
        lines.append("")
    if review_notes:
        lines += ["## 审查说明", ""]
        lines += [f"- [{lab}] {txt}" for lab, txt in review_notes]
        lines.append("")

    report_path = work_dir / "report.md"
    report_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    brief: List[str] = []
    if scope_line:
        brief += [scope_line, ""]
    brief += ["### 审查结论", ""]
    if merged:
        brief += [
            f"本次审查共发现 **{len(merged)} 条合规命中**：全剧骨架层 {len(series_hits)} 条，单集正文层 {len(ep_hits)} 条，涉及 {ep_text}。",
            "",
            summary_text,
            "",
            f"完整剧本引文、命中依据、规则原文及规则来源见：[详细审查报告]({report_path.resolve()})。",
        ]
    else:
        brief += [
            "在本次审查范围内，**未发现合规命中项**。",
            "",
            f"审查记录见：[详细审查报告]({report_path.resolve()})。",
        ]
    (work_dir / "report-brief.md").write_text("\n".join(brief).rstrip() + "\n", encoding="utf-8")

    return {
        "ok": True,
        "progress": progress,
        "finding_count": len(merged),
        "dedup_removed": dedup_count,
        "report": str(report_path.resolve()),
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify per-pass review JSON files and merge into report.md.")
    parser.add_argument("work_dir", help="Working directory produced by split_script.py.")
    parser.add_argument(
        "--rules-root",
        default=None,
        help="Path to skill references/ directory (defaults to ../references relative to this script).",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="Allow merging when only a subset of episodes have been reviewed.",
    )
    args = parser.parse_args()

    work_dir = Path(args.work_dir)
    if args.rules_root:
        refs_dir = Path(args.rules_root)
    else:
        refs_dir = Path(__file__).resolve().parent.parent / "references"

    result = verify_and_merge(work_dir, refs_dir, allow_partial=args.allow_partial)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
