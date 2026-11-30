#!/usr/bin/env python3
"""Deterministic episode splitter for Chinese short-drama scripts.

Splits a raw script (.txt, .md, .docx, or a directory of episode files) into:
  - meta.md                (title, synopsis, character sheet, pre-episode notes)
  - episodes/E01.md ...    (exact verbatim text per episode, zero rewriting)
  - manifest.json          (line ranges, headings, char counts, diagnostics, episode index)
  - boundaries.draft.json  (auto mode only: an editable line-range plan)

Modes:
  inspect (--inspect) -- report layout only. Makes no boundary decision.
  plan (--plan F) -- cut a single file on line ranges the agent already wrote.
  directory input -- one episode file per source file. No heading guess.

A single script file with neither --inspect nor --plan is refused. Do not let
the heading parser decide episode boundaries: a later verbatim check cannot
tell that two episodes were merged.

Usage:
  python split_script.py <input_path> --out <output_dir> --inspect
  python split_script.py <input_path> --out <output_dir> --plan boundaries.json

Exit codes:
  0  clean split, no blocking diagnostic
  2  split written but boundaries need review (see manifest.json -> diagnostics)
  1  hard failure (bad input, invalid plan, coverage violation)

Design rule: this script never rewrites script text. It only assigns line
ranges to files, so every downstream verbatim quote check stays meaningful.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# Matches optional dump line prefix like "0031|"
LINE_PREFIX_RE = re.compile(r"^\s*\d+\|")

# Chinese numeral mapping for episode numbers (supports up to 999)
CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
CN_UNITS = {"十": 10, "百": 100}

# Episode heading patterns (matched against stripped line without optional "0031|").
# Keeps matching strict so dialogue mentioning "第一集我就看懂了" is not misclassified.
EPISODE_PATTERNS = [
    # e.g. 第一集 / 第1集： / ### 第十二集 副标题 / 【第03集】 / （第3集）
    re.compile(
        r"^(?:#{1,6}\s*)?[【\[（(]?\s*第\s*([0-9一二两三四五六七八九十百零〇]{1,6})\s*[集话回章]\s*[】\]）)]?"
        r"(?:\s*[:：\-—·\s]\s*(.{0,30}))?\s*$"
    ),
    # e.g. EP01 / EP 1: 标题 / Episode 12 / E01
    re.compile(
        r"^(?:#{1,6}\s*)?[【\[（(]?\s*(?:EPISODE|EP|E)\s*[-_.]?\s*(\d{1,4})\s*[】\]）)]?"
        r"(?:\s*[:：\-—·\s]\s*(.{0,30}))?\s*$",
        re.IGNORECASE,
    ),
]

# Reject lines that look like dialogue (contain speaker quotes or sentence punctuation mid-line)
DIALOGUE_GUARD_RE = re.compile(r"[“”\"「」『』？?！!。，,；;]")

# Loose scanner: anything that STARTS like an episode marker, regardless of the
# strict parser's length and punctuation guards. Used only to surface candidates
# the strict parser rejected, so failures become visible instead of silent.
LOOSE_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?[【\[（(]?\s*(?:"
    r"第\s*[0-9一二两三四五六七八九十百零〇]{1,6}\s*[集话回章节幕]"
    r"|(?:EPISODE|EP|E)\s*[-_.]?\s*\d{1,4}(?!\d)"
    r")(?=[\s:：\-—·、）)】\]]|$)",
    re.IGNORECASE,
)

# Episode footer markers that must never be mistaken for a new episode heading.
FOOTER_TAIL_RE = re.compile(r"[完终]\s*[)）]?\s*$")

# A line this long that still starts like an episode marker is almost always a
# heading with a long subtitle, not dialogue.
MAX_HEADING_LEN = 50

# Episodes shorter than this are suspicious in a split script (often a footer
# that was adopted as a heading).
TINY_EPISODE_CHARS = 40

EPISODE_ID_RE = re.compile(r"^E\d{2,4}(_\d+)?$")


def cn_to_int(token: str) -> Optional[int]:
    token = token.strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    total = 0
    current = 0
    for ch in token:
        if ch in CN_DIGITS:
            current = CN_DIGITS[ch]
        elif ch in CN_UNITS:
            unit = CN_UNITS[ch]
            if current == 0:
                current = 1
            total += current * unit
            current = 0
        else:
            return None
    total += current
    return total if total > 0 else None


def parse_episode_heading(raw_line: str) -> Optional[Tuple[int, str]]:
    """Return (episode_number, cleaned_heading) if raw_line is an episode heading."""
    line = LINE_PREFIX_RE.sub("", raw_line).strip()
    if not line or len(line) > MAX_HEADING_LEN:
        return None
    for pat in EPISODE_PATTERNS:
        m = pat.match(line)
        if not m:
            continue
        num_str = m.group(1)
        subtitle = (m.group(2) or "").strip()
        # Guard against normal dialogue like "第一集：我觉得不行。"
        if subtitle and DIALOGUE_GUARD_RE.search(subtitle):
            continue
        ep_num = cn_to_int(num_str)
        if ep_num is not None and ep_num > 0:
            return ep_num, line
    return None


def classify_heading_line(raw_line: str) -> Optional[dict]:
    """Describe a heading-like line: strict match, or why it was rejected.

    Returns None when the line does not look like an episode marker at all.
    """
    line = LINE_PREFIX_RE.sub("", raw_line).strip()
    if not line:
        return None
    if not LOOSE_HEADING_RE.match(line):
        return None

    info = {
        "text": line,
        "strict": False,
        "episode_num": None,
        "reason": None,
        "footer_like": bool(FOOTER_TAIL_RE.search(line) and len(line) <= 12),
    }

    if len(line) > MAX_HEADING_LEN:
        info["reason"] = "too_long"
        return info

    parsed = parse_episode_heading(raw_line)
    if parsed is not None:
        info["strict"] = True
        info["episode_num"] = parsed[0]
        return info

    info["reason"] = "dialogue_like" if DIALOGUE_GUARD_RE.search(line) else "unparsed"
    return info


def scan_heading_candidates(lines: List[str]) -> List[dict]:
    """Loose scan: every heading-like line with its strict-parser verdict."""
    out: List[dict] = []
    for idx, line in enumerate(lines):
        info = classify_heading_line(line)
        if info is None:
            continue
        info["line"] = idx + 1
        out.append(info)
    return out


SCENE_HEADING_RE = re.compile(r"^\s*\d{1,3}\s*[-–—.]\s*\d{1,3}\b")
SEPARATOR_RE = re.compile(r"^\s*[-=_*—~·#]{3,}\s*$")
# Standalone 上/下/中 markers: "上", "下集", "【上】", "（下）", "上部".
CHAPTER_WORD_RE = re.compile(
    r"^\s*[【\[（(]?\s*(?:上|下|中)\s*(?:集|部|篇|半部)?\s*[】\]）)]?\s*$"
)


def inspect_file(input_path: Path) -> dict:
    """Describe the script's actual layout. Reports facts, never a verdict.

    The caller (the agent) reads this report, decides what the boundaries are,
    and writes its own split script. This function deliberately does not say
    "these are the episodes".
    """
    lines = load_lines(input_path)
    total = len(lines)

    candidates = scan_heading_candidates(lines)
    scene_lines = [i + 1 for i, l in enumerate(lines) if SCENE_HEADING_RE.match(l)]
    separator_lines = [i + 1 for i, l in enumerate(lines) if SEPARATOR_RE.match(l)]
    upper_lower_lines = [i + 1 for i, l in enumerate(lines) if CHAPTER_WORD_RE.match(l)]
    blank_lines = sum(1 for l in lines if not l.strip())

    def preview(start: int, end: int) -> List[str]:
        lo = max(1, start)
        hi = min(total, end)
        return [f"{i:>5}| {lines[i - 1][:100]}" for i in range(lo, hi + 1)]

    candidate_view = []
    for cand in candidates:
        candidate_view.append(
            {
                "line": cand["line"],
                "text": cand["text"][:80],
                "strict_parser_would_accept": cand["strict"],
                "strict_parser_reason_if_not": cand["reason"],
                "context": preview(cand["line"] - 1, cand["line"] + 1),
            }
        )

    return {
        "source": str(input_path.resolve()),
        "suffix": input_path.suffix.lower() or "(none)",
        "total_lines": total,
        "total_chars": sum(len(l) for l in lines),
        "blank_lines": blank_lines,
        "nonblank_lines": total - blank_lines,
        "note": (
            "This is a layout report, not a verdict. Decide the boundaries yourself, "
            "write a split script for THIS script's format, then run verify_split.py "
            "to prove nothing was lost."
        ),
        "head": preview(1, 25),
        "tail": preview(total - 9, total),
        "heading_like_lines": candidate_view,
        "heading_like_count": len(candidate_view),
        "scene_heading_lines": {"count": len(scene_lines), "sample": scene_lines[:20]},
        "separator_lines": {"count": len(separator_lines), "sample": separator_lines[:20]},
        "standalone_upper_lower_lines": {"count": len(upper_lower_lines), "sample": upper_lower_lines[:20]},
    }


def render_inspect_report(report: dict) -> str:
    """Human/agent readable version of inspect_file()."""
    out: List[str] = []
    out.append(f"# 剧本格式体检报告")
    out.append("")
    out.append(f"- 源文件：`{report['source']}`")
    out.append(f"- 格式：`{report['suffix']}`")
    out.append(
        f"- 总行数：{report['total_lines']}（空行 {report['blank_lines']}，"
        f"非空 {report['nonblank_lines']}）；总字符：{report['total_chars']}"
    )
    out.append("")
    out.append(f"> {report['note']}")
    out.append("")
    out.append("## 开头 25 行")
    out.append("```")
    out.extend(report["head"])
    out.append("```")
    out.append("")
    out.append("## 结尾 10 行")
    out.append("```")
    out.extend(report["tail"])
    out.append("```")
    out.append("")
    out.append(f"## 疑似集号行（宽松扫描，共 {report['heading_like_count']} 条）")
    out.append("")
    if not report["heading_like_lines"]:
        out.append("无。剧本可能没有集号标题，需要你按场次/分隔线自行确定边界。")
    else:
        out.append("| 行号 | 原文（截断） | 严格解析器是否接受 | 原因 |")
        out.append("|---|---|---|---|")
        for c in report["heading_like_lines"]:
            ok = "是" if c["strict_parser_would_accept"] else "否"
            reason = c["strict_parser_reason_if_not"] or "-"
            text = c["text"].replace("|", "\\|")
            out.append(f"| {c['line']} | `{text}` | {ok} | {reason} |")
        out.append("")
        out.append("### 每条疑似集号行的上下文（前一行 / 本行 / 后一行）")
        for c in report["heading_like_lines"]:
            out.append("")
            out.append(f"**行 {c['line']}**")
            out.append("```")
            out.extend(c["context"])
            out.append("```")
    out.append("")
    out.append("## 其他结构线索")
    out.append("")
    for key, label in (
        ("scene_heading_lines", "场次行（如 `1-1 日 内 客厅`）"),
        ("separator_lines", "分隔线行"),
        ("standalone_upper_lower_lines", "独立的 上/下/中 行"),
    ):
        info = report[key]
        sample = ", ".join(str(x) for x in info["sample"]) or "-"
        out.append(f"- {label}：{info['count']} 条；示例行号：{sample}")
    return "\n".join(out) + "\n"


def read_text_file(path: Path) -> List[str]:
    raw_bytes = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw_bytes.decode(enc)
            return text.splitlines()
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace").splitlines()


def read_docx_file(path: Path) -> List[str]:
    try:
        import docx  # type: ignore

        doc = docx.Document(str(path))
        lines: List[str] = []
        for p in doc.paragraphs:
            lines.append(p.text)
        # Also append table text if script uses tables
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
        return lines
    except ImportError:
        # Zero-dependency fallback via OOXML
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        lines = []
        for p in root.findall(".//w:p", ns):
            texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
            lines.append("".join(texts))
        return lines


def load_lines(input_path: Path) -> List[str]:
    suffix = input_path.suffix.lower()
    if suffix == ".docx":
        return read_docx_file(input_path)
    if suffix in (".txt", ".md", ".markdown", ".text", ""):
        return read_text_file(input_path)
    raise ValueError(f"Unsupported input format: {suffix}. Use .txt, .md, .docx, or a directory.")


def maybe_strip_prefix(lines: List[str], strip_prefix: bool) -> List[str]:
    if not strip_prefix:
        return lines
    return [LINE_PREFIX_RE.sub("", line) for line in lines]


def check_coverage(segments: List[Tuple[str, int, int]], total_lines: int) -> List[str]:
    """Prove meta + episodes partition lines 1..total_lines exactly once.

    segments: ordered list of (label, start_line, end_line), 1-based inclusive.
    Any gap, overlap, empty range or short tail is returned as an error string.
    """
    errors: List[str] = []
    expected_start = 1
    for label, start, end in segments:
        if start > expected_start:
            errors.append(
                f"GAP before {label}: lines {expected_start}-{start - 1} are unassigned"
            )
        elif start < expected_start:
            errors.append(
                f"OVERLAP at {label}: starts at line {start} but previous segment already "
                f"covered through line {expected_start - 1}"
            )
        if end < start:
            errors.append(f"EMPTY_RANGE {label}: start {start} > end {end}")
        expected_start = end + 1
    if expected_start != total_lines + 1:
        errors.append(
            f"COVERAGE_END: segments cover through line {expected_start - 1} "
            f"but the file has {total_lines} lines"
        )
    return errors


def write_split(
    out_dir: Path,
    lines: List[str],
    total_lines: int,
    source_label: str,
    mode: str,
    meta_end_line: int,
    episode_plan: List[dict],
    strip_prefix: bool,
    diagnostics: List[dict],
    candidates: Optional[List[dict]] = None,
    extra: Optional[dict] = None,
) -> dict:
    """Write meta.md, episodes/*.md and manifest.json from a validated plan.

    episode_plan items: {"episode_id", "episode_num", "start_line", "heading"}
    Ends are derived from the next start line, so ranges are contiguous.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    ep_dir = out_dir / "episodes"
    ep_dir.mkdir(parents=True, exist_ok=True)

    # Clear stale episode files in target output directory
    for stale in ep_dir.glob("E*.md"):
        stale.unlink()

    meta_info = None
    if meta_end_line > 0:
        meta_lines = maybe_strip_prefix(lines[:meta_end_line], strip_prefix)
        if any(x.strip() for x in meta_lines):
            meta_text = "\n".join(meta_lines).rstrip() + "\n"
            (out_dir / "meta.md").write_text(meta_text, encoding="utf-8")
            meta_info = {
                "file": "meta.md",
                "start_line": 1,
                "end_line": meta_end_line,
                "char_count": len(meta_text),
            }

    episodes_meta: List[dict] = []
    segments: List[Tuple[str, int, int]] = []
    if meta_end_line > 0:
        segments.append(("meta.md", 1, meta_end_line))

    for i, item in enumerate(episode_plan):
        start_idx = item["start_line"] - 1
        end_idx = (
            episode_plan[i + 1]["start_line"] - 1 if i + 1 < len(episode_plan) else total_lines
        )
        chunk = maybe_strip_prefix(lines[start_idx:end_idx], strip_prefix)
        text = "\n".join(chunk).rstrip() + "\n"
        rel_path = f"episodes/{item['episode_id']}.md"
        (out_dir / rel_path).write_text(text, encoding="utf-8")

        episodes_meta.append(
            {
                "episode_id": item["episode_id"],
                "episode_num": item["episode_num"],
                "heading": item.get("heading", ""),
                "file": rel_path,
                "start_line": start_idx + 1,
                "end_line": end_idx,
                "char_count": len(text),
            }
        )
        segments.append((rel_path, start_idx + 1, end_idx))

    coverage_errors = check_coverage(segments, total_lines)
    for msg in coverage_errors:
        diagnostics.append({"code": "COVERAGE_VIOLATION", "severity": "error", "detail": msg})

    manifest = {
        "source": source_label,
        "mode": mode,
        "total_lines": total_lines,
        "episode_count": len(episodes_meta),
        "meta": meta_info,
        "episodes": episodes_meta,
        "coverage": {
            "total_lines": total_lines,
            "covered_lines": sum(end - start + 1 for _, start, end in segments),
            "ok": not coverage_errors,
        },
        "diagnostics": diagnostics,
        "needs_review": any(d.get("severity") in ("error", "warning") for d in diagnostics),
        "blocking": any(d.get("severity") == "error" for d in diagnostics),
    }
    if candidates is not None:
        manifest["heading_candidates"] = candidates
    if extra:
        manifest.update(extra)

    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def build_auto_diagnostics(
    candidates: List[dict],
    episodes_meta: List[dict],
    total_lines: int,
    lines: Optional[List[str]] = None,
    meta_end_line: int = 0,
) -> List[dict]:
    """Turn every silent-guess risk in auto mode into an explicit diagnostic."""
    diagnostics: List[dict] = []
    adopted_lines = {e["start_line"] for e in episodes_meta}

    # char_count and end_line are only known after cutting, so derive them here.
    if lines is not None:
        for i, ep in enumerate(episodes_meta):
            start_idx = ep["start_line"] - 1
            end_idx = (
                episodes_meta[i + 1]["start_line"] - 1
                if i + 1 < len(episodes_meta)
                else total_lines
            )
            ep["end_line"] = end_idx
            ep["char_count"] = len("\n".join(lines[start_idx:end_idx]))

    for cand in candidates:
        if cand["strict"]:
            if cand["footer_like"]:
                diagnostics.append(
                    {
                        "code": "FOOTER_AS_HEADING",
                        "severity": "error",
                        "line": cand["line"],
                        "detail": (
                            f"Line {cand['line']} looks like an episode footer "
                            f"({cand['text']!r}) but was adopted as a new episode heading. "
                            "Fix the boundaries with --plan."
                        ),
                    }
                )
            continue

        if cand["line"] in adopted_lines:
            continue

        # A heading-like line that landed before the first accepted heading was
        # folded into meta.md together with its whole episode: that is blocking,
        # not a hint. Past the first heading the same ambiguity only risks merging
        # two episodes, so it stays a warning.
        swallowed = cand["line"] <= meta_end_line
        severity = "error" if swallowed else "warning"
        swallowed_note = (
            " It sits before the first accepted heading, so that whole episode was "
            "swallowed into meta.md."
            if swallowed
            else " Its episode may have been merged into the previous segment."
        )

        if cand["reason"] == "too_long":
            diagnostics.append(
                {
                    "code": "HEADING_TOO_LONG",
                    "severity": severity,
                    "line": cand["line"],
                    "detail": (
                        f"Line {cand['line']} starts like an episode heading but is "
                        f"{len(cand['text'])} chars (limit {MAX_HEADING_LEN}), so it was ignored."
                        + swallowed_note
                        + " Confirm boundaries with --plan."
                    ),
                }
            )
        elif cand["reason"] == "dialogue_like":
            diagnostics.append(
                {
                    "code": "HEADING_LIKE_DIALOGUE",
                    "severity": severity,
                    "line": cand["line"],
                    "detail": (
                        f"Line {cand['line']} starts like an episode marker but contains "
                        f"dialogue punctuation: {cand['text'][:40]!r}"
                        + swallowed_note
                        + " Confirm with --plan if it is a heading."
                    ),
                }
            )
        else:
            diagnostics.append(
                {
                    "code": "UNCONFIRMED_HEADING",
                    "severity": severity,
                    "line": cand["line"],
                    "detail": (
                        f"Line {cand['line']} starts like an episode marker but did not "
                        f"match the strict heading pattern: {cand['text'][:40]!r}"
                        + swallowed_note
                        + " Confirm with --plan if it is a heading."
                    ),
                }
            )

    # Duplicate episode numbers mean the same episode was cut twice.
    counts: Dict[int, int] = {}
    for ep in episodes_meta:
        counts[ep["episode_num"]] = counts.get(ep["episode_num"], 0) + 1
    dups = sorted(num for num, n in counts.items() if n > 1)
    if dups:
        diagnostics.append(
            {
                "code": "DUPLICATE_EPISODE_NUM",
                "severity": "error",
                "detail": (
                    f"Episode numbers appear more than once: {dups}. Each episode was "
                    "split into multiple parts, usually because a footer or a repeated "
                    "heading was treated as a new episode. Fix with --plan."
                ),
            }
        )

    # Numbering gaps: worth a human look, not necessarily wrong.
    nums = sorted(counts)
    if nums:
        expected = list(range(nums[0], nums[0] + len(nums)))
        if nums != expected:
            missing = sorted(set(expected) - set(nums))
            diagnostics.append(
                {
                    "code": "EPISODE_NUMBER_GAP",
                    "severity": "warning",
                    "detail": f"Episode numbering is not contiguous; missing {missing}.",
                }
            )

    for ep in episodes_meta:
        if ep["char_count"] < TINY_EPISODE_CHARS:
            diagnostics.append(
                {
                    "code": "TINY_EPISODE",
                    "severity": "warning",
                    "episode_id": ep["episode_id"],
                    "detail": (
                        f"{ep['episode_id']} has only {ep['char_count']} chars "
                        f"(lines {ep['start_line']}-{ep['end_line']}); check whether a "
                        "heading or footer was mis-split."
                    ),
                }
            )

    return diagnostics


def split_single_file(input_path: Path, out_dir: Path, strip_prefix: bool) -> dict:
    lines = load_lines(input_path)
    total_lines = len(lines)
    candidates = scan_heading_candidates(lines)

    markers: List[Tuple[int, int, str]] = []  # (line_idx_0based, ep_num, heading)
    for idx, line in enumerate(lines):
        parsed = parse_episode_heading(line)
        if parsed is not None:
            ep_num, heading = parsed
            markers.append((idx, ep_num, heading))

    if not markers:
        # No episode heading found: keep the whole text as meta and block.
        out_dir.mkdir(parents=True, exist_ok=True)
        out_lines = maybe_strip_prefix(lines, strip_prefix)
        (out_dir / "meta.md").write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        diagnostics = [
            {
                "code": "NO_HEADINGS",
                "severity": "error",
                "detail": (
                    "No episode heading matched the strict pattern. The full text is in "
                    "meta.md. Confirm the boundaries and rerun with --plan."
                ),
            }
        ]
        manifest = {
            "source": str(input_path.resolve()),
            "mode": "single_file",
            "total_lines": total_lines,
            "episode_count": 0,
            "warning": "No episode headings matched. Full text saved to meta.md; "
            "write boundaries.json and rerun with --plan.",
            "meta": {
                "file": "meta.md",
                "start_line": 1,
                "end_line": total_lines,
                "char_count": sum(len(x) for x in out_lines),
            },
            "episodes": [],
            "coverage": {"total_lines": total_lines, "covered_lines": total_lines, "ok": True},
            "diagnostics": diagnostics,
            "needs_review": True,
            "blocking": True,
            "heading_candidates": candidates,
        }
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        write_boundaries_draft(out_dir, total_lines, markers, candidates)
        return manifest

    first_ep_idx = markers[0][0]
    width = max(2, len(str(max(m[1] for m in markers))))
    seen_nums: Dict[int, int] = {}
    episode_plan: List[dict] = []

    for start_idx, ep_num, heading in markers:
        count = seen_nums.get(ep_num, 0) + 1
        seen_nums[ep_num] = count
        suffix = f"_{count}" if count > 1 else ""
        episode_plan.append(
            {
                "episode_id": f"E{str(ep_num).zfill(width)}{suffix}",
                "episode_num": ep_num,
                "start_line": start_idx + 1,
                "heading": heading,
            }
        )

    diagnostics = build_auto_diagnostics(
        candidates, episode_plan, total_lines, lines, first_ep_idx
    )
    manifest = write_split(
        out_dir=out_dir,
        lines=lines,
        total_lines=total_lines,
        source_label=str(input_path.resolve()),
        mode="single_file",
        meta_end_line=first_ep_idx,
        episode_plan=episode_plan,
        strip_prefix=strip_prefix,
        diagnostics=diagnostics,
        candidates=candidates,
        extra={"boundaries_draft": "boundaries.draft.json"},
    )
    write_boundaries_draft(out_dir, total_lines, markers, candidates)
    return manifest


def write_boundaries_draft(
    out_dir: Path,
    total_lines: int,
    markers: List[Tuple[int, int, str]],
    candidates: List[dict],
) -> None:
    """Emit an editable plan: the agent fixes line numbers, then reruns with --plan."""
    meta_end = markers[0][0] if markers else total_lines
    draft = {
        "_comment": (
            "Edit start_line / episode_id, then rerun: "
            "python split_script.py <input> --out <dir> --plan boundaries.json. "
            "Segments must cover every line exactly once (meta 1..meta_end_line, "
            "then episodes in order)."
        ),
        "total_lines": total_lines,
        "meta_end_line": meta_end,
        "episodes": [
            {
                "episode_id": f"E{str(num).zfill(2)}",
                "episode_num": num,
                "start_line": idx + 1,
                "heading": heading,
            }
            for idx, num, heading in markers
        ],
        "review_these_candidates": [
            {"line": c["line"], "text": c["text"][:60], "reason": c["reason"]}
            for c in candidates
            if not c["strict"]
        ],
    }
    (out_dir / "boundaries.draft.json").write_text(
        json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def load_plan(plan_path: Path, total_lines: int) -> Tuple[Optional[dict], List[str]]:
    """Validate an agent-authored boundary plan. Returns (plan, errors)."""
    errors: List[str] = []
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, [f"PLAN_UNREADABLE: {exc}"]

    declared_total = plan.get("total_lines")
    if declared_total is not None and int(declared_total) != total_lines:
        errors.append(
            f"PLAN_TOTAL_LINES: plan says {declared_total} lines but the file has {total_lines}. "
            "The input changed or the plan is stale."
        )

    meta_end = plan.get("meta_end_line")
    meta_end = 0 if meta_end in (None, "") else int(meta_end)
    if meta_end < 0 or meta_end > total_lines:
        errors.append(f"PLAN_META_END: meta_end_line {meta_end} outside 1..{total_lines}")

    episodes = plan.get("episodes") or []
    if not isinstance(episodes, list) or not episodes:
        errors.append("PLAN_NO_EPISODES: 'episodes' must be a non-empty list")
        return None, errors

    seen_ids: set = set()
    prev_start = meta_end
    for i, ep in enumerate(episodes):
        if not isinstance(ep, dict):
            errors.append(f"PLAN_EPISODE_NOT_OBJECT: episodes[{i}]")
            continue
        eid = str(ep.get("episode_id") or "").strip()
        if not EPISODE_ID_RE.match(eid):
            errors.append(f"PLAN_BAD_EPISODE_ID: {eid!r} must look like E01 / E012 / E01_2")
        elif eid in seen_ids:
            errors.append(f"PLAN_DUPLICATE_EPISODE_ID: {eid}")
        seen_ids.add(eid)

        start = ep.get("start_line")
        if not isinstance(start, int):
            errors.append(f"PLAN_BAD_START_LINE: {eid} start_line must be an integer")
            continue
        if start <= meta_end:
            errors.append(
                f"PLAN_START_BEFORE_META: {eid} starts at line {start} but meta ends at {meta_end}"
            )
        if start <= prev_start:
            errors.append(
                f"PLAN_NOT_INCREASING: {eid} starts at line {start}, previous segment "
                f"already reached line {prev_start}"
            )
        if start > total_lines:
            errors.append(f"PLAN_START_BEYOND_EOF: {eid} starts at line {start} > {total_lines}")
        prev_start = start

    if errors:
        return None, errors

    first_start = episodes[0]["start_line"]
    if first_start != meta_end + 1:
        errors.append(
            f"PLAN_META_GAP: first episode starts at line {first_start} but meta_end_line is "
            f"{meta_end}; lines {meta_end + 1}-{first_start - 1} would be unassigned"
        )
        return None, errors

    normalized = []
    for ep in episodes:
        eid = str(ep["episode_id"]).strip()
        num = ep.get("episode_num")
        if not isinstance(num, int):
            m = re.search(r"\d+", eid)
            num = int(m.group(0)) if m else 0
        normalized.append(
            {
                "episode_id": eid,
                "episode_num": num,
                "start_line": ep["start_line"],
                "heading": str(ep.get("heading") or ""),
            }
        )
    return {"meta_end_line": meta_end, "episodes": normalized}, []


def split_single_file_with_plan(
    input_path: Path, out_dir: Path, strip_prefix: bool, plan_path: Path
) -> dict:
    lines = load_lines(input_path)
    total_lines = len(lines)
    plan, plan_errors = load_plan(plan_path, total_lines)
    if plan_errors:
        return {
            "source": str(input_path.resolve()),
            "mode": "plan",
            "total_lines": total_lines,
            "episode_count": 0,
            "meta": None,
            "episodes": [],
            "diagnostics": [
                {"code": err.split(":")[0], "severity": "error", "detail": err}
                for err in plan_errors
            ],
            "needs_review": True,
            "blocking": True,
        }

    candidates = scan_heading_candidates(lines)
    diagnostics = [
        {
            "code": "PLAN_APPLIED",
            "severity": "info",
            "detail": f"Boundaries taken from {plan_path.name}; no heading guessing.",
        }
    ]

    manifest = write_split(
        out_dir=out_dir,
        lines=lines,
        total_lines=total_lines,
        source_label=str(input_path.resolve()),
        mode="plan",
        meta_end_line=plan["meta_end_line"],
        episode_plan=plan["episodes"],
        strip_prefix=strip_prefix,
        diagnostics=diagnostics,
        candidates=None,
        extra={"plan_file": str(plan_path.resolve())},
    )
    return manifest


def extract_num_from_filename(name: str) -> Optional[int]:
    m = re.search(r"第\s*([0-9一二两三四五六七八九十百零〇]{1,6})\s*[集话回章]", name)
    if m:
        return cn_to_int(m.group(1))
    m = re.search(r"(?:EPISODE|EP|E)\s*[-_.]?\s*(\d{1,4})", name, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.match(r"^\s*(\d{1,4})\b", name)
    if m:
        return int(m.group(1))
    return None


def split_directory(input_dir: Path, out_dir: Path, strip_prefix: bool) -> dict:
    files = sorted(
        p for p in input_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".txt", ".md", ".docx")
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    ep_dir = out_dir / "episodes"
    ep_dir.mkdir(parents=True, exist_ok=True)
    for stale in ep_dir.glob("E*.md"):
        stale.unlink()

    meta_parts: List[str] = []
    ep_files: List[Tuple[int, Path]] = []
    for p in files:
        num = extract_num_from_filename(p.stem)
        if num is None:
            lines = maybe_strip_prefix(load_lines(p), strip_prefix)
            meta_parts.append(f"<!-- source: {p.name} -->\n" + "\n".join(lines).rstrip())
        else:
            ep_files.append((num, p))

    ep_files.sort(key=lambda x: (x[0], x[1].name))
    meta_info = None
    if meta_parts:
        meta_text = "\n\n".join(meta_parts) + "\n"
        (out_dir / "meta.md").write_text(meta_text, encoding="utf-8")
        meta_info = {"file": "meta.md", "char_count": len(meta_text)}

    episodes_meta = []
    width = max(2, len(str(max((n for n, _ in ep_files), default=1))))
    seen_nums: Dict[int, int] = {}
    for ep_num, p in ep_files:
        lines = maybe_strip_prefix(load_lines(p), strip_prefix)
        text = "\n".join(lines).rstrip() + "\n"
        count = seen_nums.get(ep_num, 0) + 1
        seen_nums[ep_num] = count
        suffix = f"_{count}" if count > 1 else ""
        ep_code = f"E{str(ep_num).zfill(width)}{suffix}"
        rel_path = f"episodes/{ep_code}.md"
        (out_dir / rel_path).write_text(text, encoding="utf-8")
        episodes_meta.append(
            {
                "episode_id": ep_code,
                "episode_num": ep_num,
                "heading": p.name,
                "file": rel_path,
                "char_count": len(text),
            }
        )

    diagnostics: List[dict] = []
    counts: Dict[int, int] = {}
    for ep in episodes_meta:
        counts[ep["episode_num"]] = counts.get(ep["episode_num"], 0) + 1
    dups = sorted(num for num, n in counts.items() if n > 1)
    if dups:
        diagnostics.append(
            {
                "code": "DUPLICATE_EPISODE_NUM",
                "severity": "error",
                "detail": f"Multiple files map to episode numbers {dups}; check filenames.",
            }
        )
    for ep in episodes_meta:
        if ep["char_count"] < TINY_EPISODE_CHARS:
            diagnostics.append(
                {
                    "code": "TINY_EPISODE",
                    "severity": "warning",
                    "episode_id": ep["episode_id"],
                    "detail": f"{ep['episode_id']} has only {ep['char_count']} chars.",
                }
            )
    if not episodes_meta:
        diagnostics.append(
            {
                "code": "NO_EPISODE_FILES",
                "severity": "error",
                "detail": (
                    "No filename contained an episode number. Rename the files or split "
                    "a single merged file instead."
                ),
            }
        )

    manifest = {
        "source": str(input_dir.resolve()),
        "mode": "directory",
        "episode_count": len(episodes_meta),
        "meta": meta_info,
        "episodes": episodes_meta,
        "coverage": {"ok": True, "note": "directory mode has no line ranges"},
        "diagnostics": diagnostics,
        "needs_review": any(d.get("severity") in ("error", "warning") for d in diagnostics),
        "blocking": any(d.get("severity") == "error" for d in diagnostics),
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def summarize(manifest: dict, out_dir: Path) -> dict:
    return {
        "out": str(out_dir.resolve()),
        "mode": manifest.get("mode"),
        "episode_count": manifest.get("episode_count"),
        "episodes": [
            {
                "id": e["episode_id"],
                "num": e.get("episode_num"),
                "lines": f"{e.get('start_line')}-{e.get('end_line')}"
                if e.get("start_line")
                else "-",
                "chars": e.get("char_count"),
                "heading": (e.get("heading") or "")[:30],
            }
            for e in manifest.get("episodes", [])
        ],
        "coverage_ok": (manifest.get("coverage") or {}).get("ok"),
        "diagnostics": manifest.get("diagnostics", []),
        "needs_review": manifest.get("needs_review"),
        "blocking": manifest.get("blocking"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Split a short-drama script verbatim into meta.md and per-episode files."
    )
    parser.add_argument("input_path", help="Path to script file (.txt, .md, .docx) or directory of episode files.")
    parser.add_argument("--out", required=True, help="Output working directory.")
    parser.add_argument(
        "--strip-line-prefix",
        action="store_true",
        help="Strip leading '0031|' dump line prefixes if present.",
    )
    parser.add_argument(
        "--inspect",
        action="store_true",
        help=(
            "Only report the script's layout (line count, heading-like lines with "
            "context, scene/separator clues) and write format-report.md. Makes no "
            "boundary decision: you write the split script for this format."
        ),
    )
    parser.add_argument(
        "--plan",
        default=None,
        help=(
            "Agent-authored boundaries JSON with line ranges. When given, the script "
            "does not guess episode boundaries; it only cuts on the declared lines."
        ),
    )
    args = parser.parse_args()

    in_path = Path(args.input_path)
    out_dir = Path(args.out)
    if not in_path.exists():
        print(f"Error: input path not found: {in_path}", file=sys.stderr)
        return 1

    if in_path.is_dir():
        if args.plan or args.inspect:
            print(
                "Error: --plan/--inspect are only supported for a single script file, not a directory.",
                file=sys.stderr,
            )
            return 1
        manifest = split_directory(in_path, out_dir, args.strip_line_prefix)
    elif args.inspect:
        report = inspect_file(in_path)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "format-report.md").write_text(
            render_inspect_report(report), encoding="utf-8"
        )
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 0
    elif args.plan:
        manifest = split_single_file_with_plan(
            in_path, out_dir, args.strip_line_prefix, Path(args.plan)
        )
    else:
        print(
            "Error: refusing to guess episode boundaries for a single script. "
            "Run with --inspect, then write split_this.py from format-report.md. "
            "A verbatim coverage check cannot tell that two episodes were merged.",
            file=sys.stderr,
        )
        return 1

    print(json.dumps(summarize(manifest, out_dir), ensure_ascii=True, indent=2))

    if manifest.get("blocking"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
