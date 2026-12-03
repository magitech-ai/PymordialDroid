# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root — the workspace vocabulary (Pymordial ecosystem terms, device automation concepts, fleet management terminology). _Not yet present; will be created lazily by `/domain-modeling` when terms get resolved._
- **`docs/adr/`** — one file per decision, `00NN-<slug>.md`, titled `# D-0XX — Title`. _Not yet present; will be created lazily when the first ADR is recorded._
- **`.agents/knowledge/`** — Open Knowledge Format bundle containing architecture docs (`architecture.md`), ecosystem index (`index.md`), and domain concepts. This is the primary knowledge source for this repo.

If any of these files don't exist in a *different* repo you're visiting, **proceed silently**. Don't flag their absence; don't suggest creating them upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates them lazily when terms or decisions actually get resolved. In *this* repo, the setup skill has run (D-034), so the agent configuration under `docs/agents/` exists.

## File structure

Single-context repo:

```
/
├── GLOSSARY.md           ← to be created when vocabulary stabilizes
├── docs/
│   ├── adr/              ← to be created when first ADR is recorded
│   │   ├── README.md     ← index and migration note
│   │   └── 0001-*.md
│   └── agents/           ← this directory: per-repo agent configuration
└── .agents/
    └── knowledge/        ← OKF bundle (architecture.md, index.md, concepts/)
```

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts D-010 (human merge gate), but worth reopening because…_

Corrections are append-only: a superseding ADR names the one it replaces and marks it superseded (see D-035 superseding the DECISIONS.md log convention, or D-032 amending D-031) — files are never rewritten in place. The same discipline applies to soul-space notes.
