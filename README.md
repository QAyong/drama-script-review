# drama-script-review

中文说明：[README.zh-CN.md](README.zh-CN.md)

Agent skill for reviewing a Chinese short-drama script against mainland Chinese short-drama and short-video content rules.

It checks compliance only. It does not score pacing, hooks, or story quality, and it does not rewrite the script.

## What it does

1. Split a long script into verbatim episode files. The agent decides the episode boundaries; `verify_split.py` only proves no text was lost.
2. Write a plot skeleton: who acts, how the story is staged, where it stands, and which episode to reopen.
3. Review the whole series, then each episode. A short checklist decides which rule file to open.
4. Re-check existing findings against the plot skeleton. This pass can keep a finding, replace its quote, or drop it. It does not add findings.
5. `verify_and_merge.py` checks that every quote is verbatim, every rule id exists, and forbidden labels are absent, then writes the report.

## Layout

- `SKILL.md` — workflow for the agent
- `references/` — checklists, skeleton template, and rule files loaded on demand
- `scripts/` — split check, quote check, and rule-library maintenance
- `maintenance/` — build-time rule master and source registry; not loaded during a review

## License

Apache License 2.0. See [LICENSE](LICENSE).

Copyright 2026 QAyong.
