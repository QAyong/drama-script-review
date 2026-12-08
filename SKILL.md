---
name: drama-script-review
description: Review a Chinese short-drama script for content compliance. Use when the user asks to 审短剧、审剧本、合规审查、短剧审核, or to check a script against the short-video rules. Enforce an input gate, preprocess long scripts into verbatim episode slices and a compliance skeleton card, review the whole-series skeleton first and each episode second with per-episode state files, re-check those findings against the plot skeleton, then run deterministic quote/rule verification before delivery. Not for story quality, pacing, hook scoring, or rewriting the script.
---

# Review a short drama for compliance

Review the supplied script as written. Do not rewrite the script into another format. Judge compliance only. Pacing, hooks, typos, and whether a scene is satisfying are not findings.

The output language is Chinese. Do not assign `必须改`, `建议改`, or `无法判断`.

Judge only under the mainland-Chinese short-drama and short-video rules already in this skill. Do not apply another country's platform standard, and do not add a finding because a scene feels unsuitable for the internet. Fantasy, ghosts, and revenge are not exempt. This stance does not make an unopened rule applicable.

## Gate: Check input before starting

Before Step 0 or Step 1, check whether the input contains readable script text.

- **Missing script body / unreadable file / only a one-line idea**: Stop immediately. Output only a short gap list (what is missing and what the user needs to supply) and wait. Do not guess or review.
- **Partial script (e.g. only episodes 1–10) or missing title/synopsis (`meta.md`)**: Continue, and record a scope declaration in output notes (e.g. `仅审前10集，未完结结局不作脑补` or `无剧名简介，W09 未适用`).

## Workflow

Do not read `references/series/` or `references/rules/` before the matching checklist selects them. Never read `maintenance/` during review; it holds the maintenance master and source registry, not review rules.

### Execution mode

Choose one mode before Step 0 based on the host environment and input size:

- **Script-backed workspace mode**: Use when the host can write local workspace files and run Python, AND the input is a file (`.txt`, `.md`, `.docx`), a folder of episode files, or a script with more than 3 episodes. Use `<work_dir>` state files and run the narrow-bridge Python scripts in Steps 0 and 4.
- **Direct text mode (no shell / no Python / short 1–3 episode paste)**: Use when the host does not provide Python or a writable workspace (for example, canvas or studio agents such as 影策 or Toonflow Skill-only mode), or when the input is a short pasted excerpt of 1–3 episodes. Do not call `scripts/*.py` or fabricate script runs. Follow the same review order in-turn (plot skeleton for >3 episodes → Step 1 whole-series → Step 2 episode-by-episode → Step 3 skeleton re-review → Step 4 manual verification). If a long script exceeds what fits reliably in context, review it in explicit episode batches and declare the covered range rather than silently skipping episodes.

### Step 0: Preprocess (inline condition)

- **Script-backed workspace mode**: Run Step 0a and Step 0b.
- **Direct text mode**: Skip Step 0a (use the episode boundaries already present in the user's input or studio nodes, and record how boundaries were determined if not explicitly numbered). If the input has more than 3 episodes, still run Step 0b in-turn to build the plot skeleton before Step 1; for 1–3 episodes, skip Step 0 entirely and review directly in Steps 1–4.

1. **0a. Split verbatim — you decide the boundaries, the script proves nothing was lost (narrow bridge):**
   Script formats vary wildly (`第一集`, `第1集：副标题`, `EP01`, `1-1 日 内 客厅`, `【上集】`, separators only, no markers at all). No fixed regex can cover them, so **do not let a script guess boundaries for you**. Three moves:

   a. **Inspect the layout** — run:
      ```powershell
      python scripts/split_script.py "<input_path>" --out "<work_dir>" --inspect
      ```
      Read `<work_dir>/format-report.md`. It reports total lines, every heading-like line with its surrounding context, and scene/separator clues. **It is a layout report, not a verdict.** Nothing in it decides where episodes begin.

   b. **Write a split script for THIS format.** Put it at `<work_dir>/split_this.py` (kept on disk so the split is reproducible and auditable). It must read the original file and write, directly:
      - `<work_dir>/meta.md` — front matter before episode 1 (may be absent)
      - `<work_dir>/episodes/E01.md` … `ENN.md` — one file per episode, content copied **verbatim, line for line**, including the heading line itself
      - `<work_dir>/manifest.json` — `source`, `total_lines`, `episode_count`, `episodes[]` with `episode_id`/`episode_num`/`file` (e.g. `episodes/E01.md`)/`heading`/`start_line`/`end_line`

      Never retype or paraphrase script text. Slice by line index so bytes are preserved. Do not run `split_script.py` without `--inspect`: its heading parser must not decide episode boundaries, including when the headings look standard. A lossless later check cannot tell that two episodes were merged into one file.

   c. **Prove the split is lossless** — run:
      ```powershell
      python scripts/verify_split.py "<input_path>" "<work_dir>" --write-report
      ```
      This script contains **no heading regex**; it only checks that `meta.md` + `episodes/*.md` cover every non-blank original line exactly once, verbatim and in order. Read `<work_dir>/split-verification.md`.

   **Stop conditions:** exit code `2` (or `errors` non-empty) means the split is lossy — `GAP`/`TAIL_LOST` = lines that would never be reviewed, `OVERLAP` = lines reviewed twice, `NOT_VERBATIM` = text was rewritten. **Fix `split_this.py` and rerun. Do not proceed to 0b with a failing verification, and never hand-patch the episode files to make it pass.**

   **Self-check the boundaries, not just the bytes:** `verify_split.py` proves every non-blank line appears once, verbatim and in order. It does not prove the episode cuts are right. Compare `episode_count` in `manifest.json` with the number of episodes the user stated, and with the heading-like lines in `format-report.md`. A mismatch (e.g. user says 40 episodes, split produced 12) is a boundary error — fix `split_this.py` and rerun. Do not review the merged files and report silently. When the script has no explicit episode markers, state in the output notes how boundaries were determined (scene numbers, separators, page breaks) and that the episode count is inferred.
2. **0b. Build the plot skeleton:** Read [references/skeleton-template.md](references/skeleton-template.md), then read `meta.md` and `episodes/E01.md`…`ENN.md` (in batches of ~10 episodes for long scripts) to write `<work_dir>/skeleton.md`. Answer only who acts, how the plot is staged, where things stand, and which episodes to reopen. Keep concrete actions and the script's own terms. Do not sort the card into `W` categories, do not label sections with rule IDs, and do not pre-decide which checklist items match. Put episode ranges on stage headings and keep one-episode markers for the lookup index. State an unresolved ending, and keep plans that appear only in `meta.md` out of the plot stages.

### Step 1: Review whole-series skeleton

Read [references/series-checklist.md](references/series-checklist.md) once alongside `meta.md` and `skeleton.md` (or the short pasted script). Select every W item (`W01`–`W09`) here, not while writing the skeleton. Match trigger signals to the through-line, character arc, ending, worldview, repeated payoff, or title/synopsis. The checklist description is not a finding, and neither is the skeleton.

For each selected `Wxx`, read `references/series/Wxx.md` and no other file in `series/`. For every candidate match, go back to `meta.md` or the anchored `episodes/Exx.md` file to copy a verbatim script quote.

In `<work_dir>` mode, write `<work_dir>/reviews/series.json` (external state):
```json
{
  "scope": "全剧",
  "selected_categories": ["W01"],
  "summary": "1–2 句话概括全剧主要问题类型（必填）",
  "notes": ["范围声明，仅一句短话，如：仅审前10集，结局未交代"],
  "remarks": [],
  "pending": [],
  "findings": [
    { "episode": "全剧", "source_file": "episodes/E03.md", "quote": "原文逐字摘录", "rule": "R-DY-002", "why": "一句话说明引文为何满足该规则" }
  ]
}
```
Do not start Step 2 until Step 1 is finished.

### Step 2: Review each episode (per-episode external state)

Review each episode independently. On resume, reuse a completed review only if its episode text is unchanged and its file is a readable JSON object with the matching `scope` and a `findings` array. Both execution modes use the episode procedure and JSON contract below.

**Optional subagent review (work directory mode, after Step 1).** When multiple episodes remain and the host exposes authorized subagents that can read the input files and write to the work directory, use them to distribute Step 2 (e.g. XTLaw `lexora_agents`). Otherwise, including short pasted mode, the lead agent reviews episodes in order.

1. Assign disjoint episode batches in isolated contexts, sized to the workers’ context and the host’s available slots. Give each worker the skill and work directory paths, its episode IDs and manifest episode numbers, and the instruction to execute Step 2 only. For the review, each worker uses only its assigned episode texts, the single-episode checklist, and the selected `Sxx` files.
2. Each worker writes only its assigned `reviews/Exx.json` files and reports which episodes finished. Review one episode at a time within a batch. Write a result even when there are no findings (`"findings": []`). Use the assigned episode ID for `scope` and the manifest episode number in each finding’s `episode` label (e.g. `第1集`).
3. The lead agent waits for workers to finish, then checks the expected files against `manifest.json`. Accept an episode only when the worker reports it complete and the file is a readable JSON object with the matching `scope` and a `findings` array. Review missing, incomplete, or malformed results locally. For a failed or interrupted assignment, confirm its writer has stopped before taking over its files. Start Step 3 once every episode in scope has a completed review. The lead agent handles Steps 3 and 4.

**Per-episode procedure**

For each episode, read [references/short-checklist.md](references/short-checklist.md) once. Select every S item (`S01`–`S16`) whose trigger signals match that episode's dialogue, written action, props, character behavior, or plot result. For each selected `Sxx`, read `references/rules/Sxx.md` and no other file in `rules/`.

In `<work_dir>` mode, write the complete result to `<work_dir>/reviews/Exx.json` after finishing the episode:
```json
{
  "scope": "E01",
  "selected_categories": ["S11"],
  "notes": [],
  "findings": [
    { "episode": "第1集", "quote": "本集原文逐字摘录", "rule": "R-SV-058", "why": "一句话说明引文为何满足该规则" }
  ]
}
```

### Step 3: Re-review findings against the plot skeleton

The lead agent does this once, after every in-scope review is complete and before `verify_and_merge.py`. Do not re-read either checklist or open any new `Wxx` / `Sxx` file. Do not add findings.

Read `skeleton.md` plus the findings in `reviews/series.json` and `reviews/Exx.json`. For a short paste with no skeleton, read that paste once as the plot map.

For each finding, place it on the plot: who did it, which stage it sits in, and whether a later stage changes it. Then keep it, fix its quote, or drop it.

- **Keep** only when the quote itself states every fact used in `why`, and the skeleton shows that fact is the through-line, the stage outcome, or the repeated pattern the rule is about. A whole-series finding has to be true of the plot as the skeleton tells it, not of one detached line.
- **Fix the quote** when the skeleton shows the event happened, but the quoted line does not state it. Reopen only that episode or `meta.md`, and replace the quote with verbatim lines that state the event. Do not paraphrase. If those lines still do not meet the rule, drop the finding.
- **Drop** when the quote is only a character-sheet label, a single shot, or a later consequence, and the skeleton does not show that this is how the plot goes. Delete the finding. Add one `remarks` line naming the episode, the rule id, and why the plot card does not support it. Do not recast it as a finding under another rule.

Genre is not a reason to drop or keep. A ghost story is not exempt, and one ghost-hand shot is not a through-line just because the rule name mentions horror.

### Step 4: Verification ring and delivery

- **In script-backed workspace mode (`<work_dir>` — run script):**
  ```powershell
  python scripts/verify_and_merge.py "<work_dir>"
  ```
  If exit code is non-zero, inspect the returned errors (`MISSING_EPISODE_REVIEWS`, `QUOTE_NOT_FOUND`, `INVALID_RULE_ID`, `FORBIDDEN_LABEL`, `MISSING_REQUIRED_FIELD`, `MISSING_SUMMARY`), jump back to the offending `reviews/*.json` to fix (re-quoting verbatim from `meta.md` / `episodes/Exx.md` or removing unsupported items), and re-run until exit code is `0` and `<work_dir>/report.md` is generated.
- **In direct text mode (no `<work_dir>` or no Python):** Manually verify every finding has: (1) an exact verbatim quote copied from the supplied script, (2) a valid active rule ID (or W01 question) from an opened rule file, (3) `规则来源` and `规则原文` copied verbatim from that opened rule file, (4) cross-layer duplicate quotes removed, and (5) zero forbidden labels (`必须改`, `建议改`, `无法判断`). Add one short note in `审查说明` stating that deterministic script verification was not run in this environment (and for long scripts, that `scripts/verify_and_merge.py` can be run locally with Python for deterministic checks).

## Evidence & completion contract

- **What counts as a match**: Every finding needs `集`, a verbatim `引文` from the script, a `规则` ID from the opened file (or one of the three questions in `series/W01.md`), and a one-sentence `why` linking the quote to the rule. No verbatim quote, no finding. Weak matches and items awaiting verification go to `pending`, never to `findings`. In script-backed workspace mode, the script copies the rule source and rule text from the rule files into the report—never write them yourself. In direct text mode, copy `规则来源` and `规则原文` verbatim from the opened rule file; never paraphrase or recall them from memory.
- **Reject shortcuts**: Use the checklist to select rules and the skeleton card to trace the plot and locate passages. Establish findings against the selected rule and the original script. Copy report quotations from `meta.md` or the episode text. Apply the same rules to power fantasies and revenge stories, and keep the two review passes and their rule files separate.
- **Not done until**: (1) All episodes in scope have been reviewed (matching `manifest.json` in workspace mode, or with partial scope explicitly declared), (2) Step 3 has kept, requoted, or dropped every existing finding without adding any, (3) Step 4 verification passes (`verify_and_merge.py` exits `0` in workspace mode, or manual verification completes in direct text mode), and (4) final output matches the format below with no severity tags or quality commentary.

## Output

In script-backed workspace mode, `verify_and_merge.py` generates two files in `<work_dir>`; do not rewrite them by hand:

- `report.md` — full report: title, `> 审查范围` line, 审查概览, 审查结论, 全剧骨架命中, 单集正文命中, 待核事项, 审查说明. Each finding shows 定位来源, 剧本引文, 规则来源, 规则原文 (copied by script from the rule files) and 命中依据 (your `why`). No findings: 命中明细 = `无`.
- `report-brief.md` — short chat-facing summary linking to `report.md`.

In the reply, show `report-brief.md` and link `report.md`.

In direct text mode, output the Chinese report directly in the reply using the same `report.md` sections (`> 审查范围`, 审查概览, 审查结论, 全剧骨架命中, 单集正文命中, 待核事项, 审查说明) and per-finding fields (`定位来源`, `剧本引文`, `规则来源`, `规则原文`, `命中依据`). No findings: 命中明细 = `无`.
