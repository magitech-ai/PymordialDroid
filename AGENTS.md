# PymordialDroid

Android device fleet automation — physical phones and wireless ADB — built on the
[Pymordial](https://github.com/magitech-ai/Pymordial) core abstractions. For BlueStacks
emulator automation see [PymordialBlue](https://github.com/magitech-ai/PymordialBlue).

For humans: start at [README.md](README.md). For domain terms, read `GLOSSARY.md`
when it exists (see `docs/agents/domain.md` for the consumer rules).

## Agent skills

### Issue tracker

Issues live in this repo's GitHub Issues (magitech-ai/PymordialDroid), used via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical triage roles use their default label strings (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` at the repo root; decisions live in `docs/adr/` — one file per decision. See `docs/agents/domain.md`.

## Working here

- CI: `.github/workflows/ci.yml` (lint + test; tests run on Windows — keep changes Windows-compatible).
- Docs live in `docs/` and deploy via MkDocs (see the docs workflow when present).
- Read the Pymordial core's README before changing contracts inherited from `pymordial.*`.
