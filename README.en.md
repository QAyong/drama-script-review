# drama-script-review

[中文说明（主文档）](README.md)

Open-source agent skill for reviewing Chinese short-drama and AI comic-drama scripts against mainland Chinese content compliance rules (174 script-applicable rules mapped to NRTA regulations, topical management notices, CNSA standards, and Douyin/Hongguo creation guidelines).

It checks compliance only—no pacing/hook scoring, no script rewriting, and no vague severity tags. Every finding requires a verbatim script quote and an explicit rule source.

## Roadmap

Alongside maintaining mainland China regulatory updates, we plan to expand into **overseas short-drama compliance**: adding international platform policies and regional content rules across key markets to support Chinese short-drama teams going global.

## Workflow

1. **Verbatim split (long scripts)**: Inspect layout, split into verbatim per-episode files, and verify lossless coverage line by line.
2. **Plot skeleton**: Record who acts, how the story is staged, where it stands, and which episodes to reopen.
3. **Two-pass review**: Review the whole-series skeleton (`W01–W09`) first, then each episode (`S01–S16`) on demand via short checklists.
4. **Skeleton re-review**: Re-check all findings against the plot skeleton to keep, requote verbatim, or drop false positives.
5. **Verification & report**: Run deterministic quote/rule verification to generate `report-brief.md` and `report.md`.

## Execution modes

- **Script-backed workspace mode** (WorkBuddy, Claude Code, and other environments with Python and a local workspace): runs verbatim split verification and `verify_and_merge.py` for deterministic quote/rule verification.
- **Direct text mode** (studio/canvas platforms without Python or shell access, such as 影策 / open-ai-canvas and Toonflow Skill-only mode): skips `scripts/*.py` and runs the same review passes directly in chat with zero runtime dependencies.

## Scope & Disclaimer

This skill covers script-text content compliance screening only. It does not cover visual/frame inspection, promotional covers/trailers, copyright clearance, or filing/registration procedures. Output is for pre-submission self-checking only and does not constitute formal legal advice.

For full Chinese documentation, regulatory source list, and legal compliance support, see [README.md](README.md).

## Compatible Open-Source Projects

This skill follows the standard `SKILL.md` layout and works directly across multiple open-source AI short-drama studios and coding agents:

- **open-ai-canvas (影策)** ([ddcat-ai/open-ai-canvas](https://github.com/ddcat-ai/open-ai-canvas)): Import directly from GitHub in the Skills library and invoke via `@skill` (direct text mode, no Python required).
- **Toonflow** ([HBAI-Ltd/Toonflow-app](https://github.com/HBAI-Ltd/Toonflow-app)): Drop the [latest release zip](https://github.com/QAyong/drama-script-review/releases/latest) into the workspace `skill/` directory or install via desktop protocol.
- **General Agent Clients** (WorkBuddy, Claude Code, ChatGPT, Doubao Office, Qwen Office): Prompt your agent directly: `"Install this short-drama compliance review skill from https://github.com/QAyong/drama-script-review and use it to review the script I provide."`

## License

Apache License 2.0. See [LICENSE](LICENSE).

Copyright 2026 QAyong.
