# Standalone Skill Integration

`skills/modeling-submission-check/` is structured as a self-contained, portable skill directory with no imports or file references outside itself.

## Copying the Skill Standalone

Copy the entire `skills/modeling-submission-check/` directory into your local agent skill location:

```text
<skills-home>/modeling-submission-check/
├── SKILL.md
├── agents/openai.yaml
├── scripts/
│   ├── check.py
│   ├── documents.py
│   ├── consistency.py
│   └── archive.py
└── references/
    ├── profiles.json
    ├── report-schema.json
    └── troubleshooting.md
```

Run `python <skills-home>/modeling-submission-check/scripts/check.py doctor --format json` to confirm standalone operation.

## Scope and provenance

This is an independent implementation. It uses no external modeling skill at runtime. The mathematical-modeling-workflow project by xingchenyd and cumcm-modeling-analyst by zhu-hailin are separate upstream resources. Their scripts, prompts and rule templates are excluded from this distribution.

## Metadata Files

- `SKILL.md`: Concise YAML frontmatter (`name`, `description`) and operational instructions for agent runtimes.
- `agents/openai.yaml`: Optional display metadata and `allow_implicit_invocation: false` policy so submission checks run explicitly on request.

## Boundary Guidance

- Keep rules customizable per user via `--profile` instead of hardcoding specific competition notices inside `SKILL.md`.
- Keep inspection read-only and offline; never couple the checker with automatic file extraction, network downloads, or OCR services unless separately maintained and disclosed.
