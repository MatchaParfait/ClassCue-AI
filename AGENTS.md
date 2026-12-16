# Agent instructions

## Project verification skills

This repository includes two project-level skills for creating and maintaining repeatable, evidence-based verification of real user-facing behavior:

- `.agents/skills/create-verification-skill/SKILL.md` — use when establishing a project-specific verification workflow or when a user-facing surface has no reliable end-to-end verification procedure. It inspects the repository, generates a dedicated `.agents/skills/verify-<app>/` skill and feature map, and requires a live proof run before handoff.
- `.agents/skills/maintain-verification-skill/SKILL.md` — use after changes that may affect mapped user-facing behavior, or when asked to audit/update the verification workflow. It checks source and drives each mapped feature live, keeping product-code fixes separate from verification documentation.

When asked to create or improve the project's verification capability, read and follow the relevant skill in full rather than inventing a parallel process. Do not claim a feature is verified without observable evidence from the real user path. If the environment cannot run the application, report the exact blocker and leave the verification status unconfirmed.

These skills are adapted from [Cursor's pstack plugin](https://github.com/cursor/plugins/tree/main/pstack/skills). Their fictional Notes feature-map examples are illustrative only; never reuse their commands or selectors as if they belonged to ClassCue.
