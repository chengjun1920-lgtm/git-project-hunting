# Hunting Audit Policy

Use this reference when modifying audit criteria or explaining the report.

## Scope

The default audit is a local static triage pass. It checks repository metadata, file layout, docs/license presence, package-manager clues, oversized files, suspicious scripts, and secret-like strings. It does not prove safety and does not execute the project.

Hunting state is maintained in two CSV files under `workdir/state`:

- `searched.csv`: fresh candidates processed in a cycle.
- `rejected.csv`: candidates rejected by keyword alignment, clone failure, score threshold, or high severity findings.

Mandatory alignment keywords are a gate before clone. A candidate must match every `--must-keyword` by default; use `--keyword-mode any` only when the user explicitly wants broader recall.

For Fable 5 web case packaging, the stricter gate is metadata-level Fable5 evidence: repo name, description, URL, topics, or language text must mention `Fable 5`, `Fable5`, `Claude Fable 5`, or `claude-fable-5`. Generic Claude, agent, vibe coding, web, game, or dashboard repositories are not enough.

## Scoring

Start each repository at 100 points.

- High severity finding: subtract 20.
- Medium severity finding: subtract 10.
- Low severity finding: subtract 4.
- Clamp the final score to 0..100.

Grades:

- A: 90-100
- B: 75-89
- C: 60-74
- D: 40-59
- F: below 40

## Finding Categories

- `secret-pattern`: Possible committed credentials or private key material.
- `dangerous-install`: Install/build scripts that pipe network content into a shell, use `sudo`, or run destructive shell commands.
- `unsafe-code`: Static code patterns such as `eval` or dynamic process execution that require manual review.
- `large-file`: Files above the configured threshold.
- `license-missing`: No root license file was found.
- `readme-missing`: No root README was found.

## Review Guidance

Prioritize repositories with high score, clear README, explicit license, recent activity, and low suspicious-script count. Manually inspect every high severity finding before rejecting or trusting a repository.
