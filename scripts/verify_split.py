#!/usr/bin/env python3
"""Prove that an agent-authored split is lossless, line by line.

This script contains NO episode-heading regex. It does not know or care how the
agent decided the boundaries. It only checks the produced files against the
ORIGINAL script:

  1. Every episodes/E*.md must be a contiguous run of original lines, verbatim,
     starting exactly where the previous segment ended.
  2. meta.md, if present, must be the original lines 1..k, verbatim.
  3. Together the segments must cover every original line exactly once: no gap,
     no overlap, no reordering, no rewritten character.
  4. manifest.json must agree with the files actually written.

What is compared: the NON-BLANK lines. Blank lines carry no script content, and
requiring an agent to reproduce them exactly would only produce false alarms
(one dropped separator would look like a lost scene). Every non-blank line must
appear exactly once, unchanged, in script order. That is the property the quote
checker downstream depends on.

Why line granularity: line ranges are exactly reproducible and an error points at
a line number the agent can fix. Comparison is on raw line text, so a single
altered character, a merged line or a dropped line fails.

Usage:
  python verify_split.py <original_script> <work_dir>
  python verify_split.py <original_script> <work_dir> --strip-line-prefix
  python verify_split.py <original_script> <work_dir> --episodes-dir episodes

Exit codes:
  0  lossless split proven
  1  hard failure (missing files, unreadable input)
  2  split is lossy or inconsistent (see the JSON report)

Output: JSON report on stdout, plus <work_dir>/split-verification.json.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional, Tuple


LINE_PREFIX_RE = re.compile(r"^\s*\d+\|")
EPISODE_FILE_RE = re.compile(r"^E(\d{2,4})(?:_(\d+))?\.md$")


def read_text_file(path: Path) -> List[str]:
    raw_bytes = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw_bytes.decode(enc).splitlines()
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace").splitlines()


def read_docx_file(path: Path) -> List[str]:
    try:
        import docx  # type: ignore

        doc = docx.Document(str(path))
        lines = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
        return lines
    except ImportError:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        lines = []
        for p in root.findall(".//w:p", ns):
            texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
            lines.append("".join(texts))
        return lines


def load_lines(path: Path) -> List[str]:
    if path.suffix.lower() == ".docx":
        return read_docx_file(path)
    return read_text_file(path)


def strip_prefixes(lines: List[str], strip_prefix: bool) -> List[str]:
    if not strip_prefix:
        return lines
    return [LINE_PREFIX_RE.sub("", line) for line in lines]


def nonblank(lines: List[str]) -> List[Tuple[int, str]]:
    """(1-based line number in its own file, text) for every non-blank line."""
    return [(i + 1, line) for i, line in enumerate(lines) if line.strip()]


def find_block(needle: List[str], haystack: List[str], start_at: int) -> Optional[int]:
    """Index where `needle` occurs contiguously in `haystack` at or after start_at."""
    if not needle:
        return None
    n, h = len(needle), len(haystack)
    for i in range(start_at, h - n + 1):
        if haystack[i : i + n] == needle:
            return i
    return None


def verify(
    original_path: Path,
    work_dir: Path,
    strip_prefix: bool = False,
    episodes_dirname: str = "episodes",
) -> dict:
    errors: List[dict] = []
    warnings: List[str] = []

    original_all = strip_prefixes(load_lines(original_path), strip_prefix)
    original_nb = nonblank(original_all)
    original_text = [t for _, t in original_nb]
    total_lines = len(original_all)
    total_nb = len(original_nb)

    if total_nb == 0:
        return {
            "ok": False,
            "errors": [{"code": "EMPTY_INPUT", "detail": "The original script has no non-blank lines."}],
            "warnings": [],
        }

    ep_dir = work_dir / episodes_dirname
    meta_path = work_dir / "meta.md"

    if not ep_dir.is_dir():
        return {
            "ok": False,
            "errors": [
                {
                    "code": "MISSING_EPISODES_DIR",
                    "detail": f"{ep_dir} not found. The split script must write episodes/*.md.",
                }
            ],
            "warnings": [],
        }

    ep_files: List[Tuple[int, int, Path]] = []
    for p in sorted(ep_dir.glob("*.md")):
        m = EPISODE_FILE_RE.match(p.name)
        if not m:
            errors.append(
                {
                    "code": "BAD_EPISODE_FILENAME",
                    "detail": (
                        f"{p.name} does not match E01.md / E012.md / E01_2.md. "
                        "verify_and_merge.py keys reviews on these names."
                    ),
                }
            )
            continue
        ep_files.append((int(m.group(1)), int(m.group(2) or 0), p))

    if not ep_files:
        errors.append(
            {"code": "NO_EPISODE_FILES", "detail": f"{ep_dir} contains no E*.md files."}
        )
        return {"ok": False, "errors": errors, "warnings": warnings}

    ep_files.sort(key=lambda t: (t[0], t[1]))
    if ep_files[0][0] != 1:
        warnings.append(
            f"First episode file is E{ep_files[0][0]:02d}, not E01. Confirm that is intended."
        )

    segments: List[dict] = []
    cursor = 0  # index into original_nb: the next content line nobody has claimed

    def consume(label: str, file_lines: List[str]) -> Optional[dict]:
        nonlocal cursor
        nb = nonblank(file_lines)
        texts = [t for _, t in nb]

        if not texts:
            warnings.append(f"{label} contains only blank lines; nothing to verify in it.")
            return None

        found = find_block(texts, original_text, cursor)
        if found is None:
            anywhere = find_block(texts, original_text, 0)
            if anywhere is not None and anywhere < cursor:
                errors.append(
                    {
                        "code": "OVERLAP",
                        "detail": (
                            f"{label} starts at original line "
                            f"{original_nb[anywhere][0]}, which an earlier segment already "
                            f"covered (the previous segment ended at line "
                            f"{original_nb[cursor - 1][0] if cursor else 0}). "
                            "The same lines would be reviewed twice."
                        ),
                    }
                )
            elif anywhere is not None:
                errors.append(
                    {
                        "code": "OUT_OF_ORDER",
                        "detail": (
                            f"{label} matches original lines "
                            f"{original_nb[anywhere][0]}-{original_nb[anywhere + len(texts) - 1][0]}, "
                            f"but the previous segment already reached line "
                            f"{original_nb[cursor - 1][0] if cursor else 0}. "
                            "Segments must follow script order."
                        ),
                    }
                )
            else:
                hint = _first_divergence(texts, original_text, cursor)
                errors.append(
                    {
                        "code": "NOT_VERBATIM",
                        "detail": (
                            f"{label} is not a contiguous verbatim block of the original "
                            f"script (searched from line "
                            f"{original_nb[cursor][0] if cursor < total_nb else 'EOF'}). "
                            f"{hint}"
                        ),
                    }
                )
            return None

        if found > cursor:
            errors.append(
                {
                    "code": "GAP",
                    "detail": (
                        f"Original lines {original_nb[cursor][0]}-"
                        f"{original_nb[found - 1][0]} ({found - cursor} content lines) "
                        f"appear in no output file before {label}. "
                        "Those lines would never be reviewed."
                    ),
                }
            )

        seg = {
            "label": label,
            "start_line": original_nb[found][0],
            "end_line": original_nb[found + len(texts) - 1][0],
            "content_lines": len(texts),
            "char_count": sum(len(t) for t in texts),
        }
        cursor = found + len(texts)
        return seg

    if meta_path.is_file():
        seg = consume("meta.md", read_text_file(meta_path))
        if seg:
            seg["kind"] = "meta"
            segments.append(seg)

    for num, part, path in ep_files:
        seg = consume(f"{episodes_dirname}/{path.name}", read_text_file(path))
        if seg:
            seg["kind"] = "episode"
            seg["episode_num"] = num
            seg["part"] = part or None
            segments.append(seg)

    if cursor < total_nb:
        errors.append(
            {
                "code": "TAIL_LOST",
                "detail": (
                    f"Original lines {original_nb[cursor][0]}-{original_nb[-1][0]} "
                    f"({total_nb - cursor} content lines) appear in no output file. "
                    "The end of the script would never be reviewed."
                ),
            }
        )

    content_codes = ("GAP", "TAIL_LOST", "OUT_OF_ORDER", "OVERLAP", "NOT_VERBATIM")
    coverage_ok = not any(e["code"] in content_codes for e in errors) and cursor == total_nb

    manifest_path = work_dir / "manifest.json"
    manifest_checked = False
    if manifest_path.is_file():
        manifest_checked = True
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append({"code": "MANIFEST_UNREADABLE", "detail": str(exc)})
            manifest = None
        if isinstance(manifest, dict):
            declared = manifest.get("episodes") or []
            declared_ids = [str(e.get("episode_id")) for e in declared]
            actual_ids = [
                f"E{num:02d}" + (f"_{part}" if part else "") for num, part, _ in ep_files
            ]
            if declared_ids != actual_ids:
                errors.append(
                    {
                        "code": "MANIFEST_MISMATCH",
                        "detail": (
                            f"manifest.json lists {declared_ids} but the files on disk are "
                            f"{actual_ids}. verify_and_merge.py trusts the manifest, so the "
                            "two must agree."
                        ),
                    }
                )

            # verify_and_merge.py reads ep["file"] and ep["episode_num"]; without
            # them the downstream step crashes instead of reporting a review gap.
            on_disk = {f"{episodes_dirname}/{p.name}" for _, _, p in ep_files}
            for entry in declared:
                ep_id = entry.get("episode_id")
                rel = entry.get("file")
                if not rel:
                    errors.append(
                        {
                            "code": "MANIFEST_MISSING_FILE",
                            "detail": (
                                f"Episode {ep_id} has no 'file' field. verify_and_merge.py "
                                f"requires it (e.g. \"{episodes_dirname}/{ep_id}.md\")."
                            ),
                        }
                    )
                elif rel.replace("\\", "/") not in on_disk:
                    errors.append(
                        {
                            "code": "MANIFEST_FILE_NOT_FOUND",
                            "detail": (
                                f"Episode {ep_id} points to {rel!r}, which is not one of "
                                f"the files on disk ({sorted(on_disk)})."
                            ),
                        }
                    )
                if not isinstance(entry.get("episode_num"), int):
                    errors.append(
                        {
                            "code": "MANIFEST_MISSING_EPISODE_NUM",
                            "detail": (
                                f"Episode {ep_id} has no integer 'episode_num'. "
                                "verify_and_merge.py uses it to build the 第N集 label."
                            ),
                        }
                    )

            if manifest.get("episode_count") not in (None, len(ep_files)):
                errors.append(
                    {
                        "code": "MANIFEST_EPISODE_COUNT",
                        "detail": (
                            f"manifest.json says episode_count="
                            f"{manifest.get('episode_count')} but {len(ep_files)} episode "
                            "files exist."
                        ),
                    }
                )
            if manifest.get("total_lines") not in (None, total_lines):
                warnings.append(
                    f"manifest.json total_lines={manifest.get('total_lines')} but the "
                    f"original has {total_lines} lines (counting blanks)."
                )
    else:
        errors.append(
            {
                "code": "MISSING_MANIFEST",
                "detail": (
                    "manifest.json is required: verify_and_merge.py reads the episode list "
                    "from it. Write source, total_lines, episode_count and episodes[]."
                ),
            }
        )

    return {
        "ok": not errors,
        "source": str(original_path.resolve()),
        "work_dir": str(work_dir.resolve()),
        "original_lines": total_lines,
        "original_content_lines": total_nb,
        "covered_content_lines": cursor,
        "coverage_ok": coverage_ok,
        "episode_count": len(ep_files),
        "segments": segments,
        "manifest_checked": manifest_checked,
        "errors": errors,
        "warnings": warnings,
        "note": (
            "Line-level proof of losslessness only. This says nothing about whether the "
            "boundaries are the RIGHT episodes; that judgement belongs to the agent and "
            "the user."
        ),
    }


def _first_divergence(written: List[str], original: List[str], cursor: int) -> str:
    """Point at the first line that differs, to make the error actionable."""
    if cursor >= len(original):
        return "The previous segment already reached the end of the script."
    if written and written[0] != original[cursor]:
        return (
            f"Expected line {cursor + 1} of the content sequence to be "
            f"{original[cursor][:60]!r}, but this file starts with {written[0][:60]!r}."
        )
    for offset, text in enumerate(written):
        pos = cursor + offset
        if pos >= len(original) or original[pos] != text:
            expected = original[pos][:60] if pos < len(original) else "(end of script)"
            return (
                f"First difference at content line {offset + 1} of this file: "
                f"expected {expected!r}, found {text[:60]!r}."
            )
    return "The block is verbatim but not adjacent to the previous segment."


def render_human(report: dict) -> str:
    out: List[str] = []
    out.append(f"# 分集无损校验：{'通过' if report.get('ok') else '不通过'}")
    out.append("")
    out.append(f"- 原始行数：{report.get('original_lines')}（其中非空 {report.get('original_content_lines')}）")
    out.append(f"- 已覆盖非空行：{report.get('covered_content_lines')}")
    out.append(f"- 集数：{report.get('episode_count')}")
    out.append(f"- 覆盖完整：{'是' if report.get('coverage_ok') else '否'}")
    out.append("")
    if report.get("errors"):
        out.append("## 错误")
        out.append("")
        for e in report["errors"]:
            out.append(f"- `{e.get('code')}`：{e.get('detail')}")
        out.append("")
    if report.get("warnings"):
        out.append("## 提示")
        out.append("")
        for w in report["warnings"]:
            out.append(f"- {w}")
        out.append("")
    if report.get("segments"):
        out.append("## 切分结果（原始行号区间）")
        out.append("")
        out.append("| 文件 | 原始行区间 | 非空行数 | 字符数 |")
        out.append("|---|---|---|---|")
        for s in report["segments"]:
            out.append(
                f"| {s['label']} | {s['start_line']}-{s['end_line']} | "
                f"{s['content_lines']} | {s['char_count']} |"
            )
        out.append("")
    out.append(f"> {report.get('note', '')}")
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prove an agent-authored split is a lossless line-level slice of the script."
    )
    parser.add_argument("original_script", help="The untouched source script (.txt/.md/.docx).")
    parser.add_argument("work_dir", help="Directory containing meta.md, episodes/ and manifest.json.")
    parser.add_argument(
        "--strip-line-prefix",
        action="store_true",
        help="Ignore leading '0031|' dump prefixes on both sides before comparing.",
    )
    parser.add_argument(
        "--episodes-dir",
        default="episodes",
        help="Episode directory name inside work_dir (default: episodes).",
    )
    parser.add_argument(
        "--write-report",
        action="store_true",
        help="Also write <work_dir>/split-verification.md next to the JSON report.",
    )
    parser.add_argument(
        "--no-auto-prefix",
        action="store_true",
        help="Disable the automatic retry that ignores uniform 'NNNN|' dump prefixes.",
    )
    args = parser.parse_args()

    original = Path(args.original_script)
    work_dir = Path(args.work_dir)
    if not original.exists():
        print(f"Error: original script not found: {original}", file=sys.stderr)
        return 1
    if not work_dir.is_dir():
        print(f"Error: work dir not found: {work_dir}", file=sys.stderr)
        return 1

    report = verify(
        original,
        work_dir,
        strip_prefix=args.strip_line_prefix,
        episodes_dirname=args.episodes_dir,
    )

    # Auto-align dump prefixes. A `NNNN|` prefix is a container artifact, not
    # script text; verify_and_merge.py normalizes it away too. Retrying with it
    # stripped avoids a confusing failure when the agent's split script dropped it.
    if not report.get("ok") and not args.strip_line_prefix and not args.no_auto_prefix:
        raw = load_lines(original)
        prefixed = sum(1 for l in raw if LINE_PREFIX_RE.match(l))
        nonblank_raw = sum(1 for l in raw if l.strip())
        if nonblank_raw and prefixed >= nonblank_raw * 0.9:
            retry = verify(
                original,
                work_dir,
                strip_prefix=True,
                episodes_dirname=args.episodes_dir,
            )
            if retry.get("ok"):
                retry.setdefault("warnings", []).append(
                    "The original carries uniform 'NNNN|' dump prefixes but the output "
                    "does not. Verification was retried with prefixes stripped on both "
                    "sides; content is lossless. Keeping the prefixes in episodes/*.md "
                    "is still preferable for traceability."
                )
                report = retry

    (work_dir / "split-verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if args.write_report:
        (work_dir / "split-verification.md").write_text(render_human(report), encoding="utf-8")

    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
