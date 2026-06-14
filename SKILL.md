---
name: git-project-hunting
description: Hunt public GitHub/Git projects and package verified Fable 5 web projects. Use when Codex needs to handle prompts such as "Fable 5 5个 web项目", repeatedly discover Fable5 candidates, avoid re-reviewing known repos with searched.csv/rejected.csv, clone aligned projects locally, run web verification, capture screenshots, and output numbered c1..cN case folders with evidence.
---

# Git Project Hunting

## Overview

Use this skill for iterative repository hunting and Fable 5 case packaging. The most important path is: given a prompt like `Fable 5 5个 web项目`, produce numbered `c1..c5` folders containing cloned source, local verification logs, screenshot evidence, `case.json`, and batch manifests.

The primary state files are `searched.csv` and `rejected.csv`.

## Required Inputs

Always require the user or task brief to provide:

- A target prompt or query. Natural-language prompts such as `Fable 5 5个 web项目` are supported.
- One or more mandatory alignment keywords for generic hunting via `--must-keyword`, or strict Fable 5 gating for Fable5 web case packaging.
- A bounded target count or `--limit`.
- A work directory where state, queues, clones, and reports can live.

If the user only provides a broad goal, choose conservative first-pass keywords from that goal and state them before running the hunt.

## Fable 5 Web Case Workflow

Run this when the user asks for `Fable 5 5个 web项目` or similar:

```bash
python3 scripts/fable5_web_hunter.py \
  "Fable 5 5个 web项目" \
  --workdir work/fable5-web \
  --target 5
```

Output structure:

```text
work/fable5-web/
├── summary.json
├── state/
│   ├── searched.csv
│   └── rejected.csv
└── cases/
    ├── manifest.csv
    ├── manifest.json
    ├── c1/
    │   ├── README.md
    │   ├── case.json
    │   ├── source/
    │   └── evidence/
    │       ├── run.log
    │       ├── 01-initial.png
    │       ├── 02-interaction.png
    │       ├── 03-result.png
    │       ├── screenshot.png
    │       └── report.json
    └── c5/
```

Acceptance rules:

- Candidate metadata must directly mention `Fable 5`, `Fable5`, `Claude Fable 5`, or `claude-fable-5`.
- Candidate should look like a runnable web app, game, demo, dashboard, visual tool, or interactive project.
- Accepted cases must start a local web server, capture `evidence/screenshot.png`, and pass the minimum visual score.
- Rejected candidates go to `state/rejected.csv`; rejected project folders are removed.

## Hunting Workflow

1. Build a GitHub query that narrows by topic, language, stars, recency, license, or domain.
2. Run `scripts/git_project_hunting.py hunt` with at least one `--must-keyword`.
3. Review `workdir/state/searched.csv` to see all newly processed candidates.
4. Review `workdir/state/rejected.csv` to see keyword rejects, clone failures, and post-audit rejects.
5. Inspect `workdir/audit-report.md` for accepted cloned repositories and static findings.
6. Repeat with refined query/keywords; the CSV state prevents duplicate work.

## State Files

`searched.csv` records fresh candidates seen during hunting, including query, repo identity, matched keywords, decision, and reason.

`rejected.csv` records candidates rejected because they missed mandatory keywords, matched reject keywords, failed clone, scored below threshold, or had too many high severity findings.

Keep these files in the same `workdir/state` directory between hunting cycles.

## Commands

Run one hunting cycle:

```bash
python3 scripts/git_project_hunting.py hunt \
  --query 'topic:agent language:TypeScript stars:>100 pushed:>2025-01-01' \
  --must-keyword agent \
  --must-keyword typescript \
  --reject-keyword tutorial \
  --workdir work/git-project-hunting \
  --limit 50
```

Search only, while still updating state:

```bash
python3 scripts/git_project_hunting.py search \
  --query 'topic:llm language:Python stars:>200' \
  --must-keyword llm \
  --state-dir work/git-project-hunting/state \
  --limit 50 \
  --output work/git-project-hunting/queue.json
```

Clone and audit can still be run separately when a queue already exists:

```bash
python3 scripts/git_project_hunting.py clone \
  --queue work/git-project-hunting/queue.json \
  --dest work/git-project-hunting/repos \
  --manifest work/git-project-hunting/clone-manifest.json

python3 scripts/git_project_hunting.py audit \
  --manifest work/git-project-hunting/clone-manifest.json \
  --output work/git-project-hunting/audit-report.json \
  --markdown work/git-project-hunting/audit-report.md
```

## Guardrails

- Always use a bounded `--limit`; never run an open-ended crawler.
- Prefer GitHub Search API or exported queue files over HTML scraping.
- Use `--sleep` for multi-page GitHub search and respect rate-limit errors.
- Clone with shallow history and blob filtering by default.
- Do not run `npm install`, project tests, build scripts, Docker files, shell installers, or arbitrary downloaded code during the first audit pass.
- Treat static findings as triage signals, not final vulnerability claims.

## Resources

- `scripts/git_project_hunting.py`: CLI for hunting, CSV state, GitHub search, shallow clone, static audit, and report generation.
- `scripts/fable5_web_hunter.py`: Natural-language `Fable 5 N个 web项目` entrypoint that creates verified numbered case folders.
- `scripts/capture_evidence.cjs`: Playwright screenshot capture and visual scoring helper used by Fable5 case packaging.
- `references/audit-policy.md`: Read when changing scoring, rejection thresholds, or report fields.
