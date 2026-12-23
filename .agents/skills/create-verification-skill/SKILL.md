---
name: create-verification-skill
description: "Generate a project-local verification skill that drives the real application the way a user does. Use when ClassCue or another app surface has no reliable scripted way to prove user-facing behavior, or when asked to create a verification skill."
disable-model-invocation: true
---

# Create a verification skill

> Adapted for ClassCue-AI from [Cursor's pstack create-verification-skill](https://github.com/cursor/plugins/blob/aa9d1dfec8a1e0a24e6cd71fb4f85d8ce66e75cb/pstack/skills/create-verification-skill/SKILL.md). The upstream MIT notice is included in [LICENSE](LICENSE).

Every serious project needs a repeatable way to drive the real app and prove behavior: launch it, exercise a feature the way a user would, and capture evidence. This skill generates a project-local skill under `.agents/skills/verify-<app>/`, tailored to the repository. Write the generated instructions for the next agent, not for a human: it should be usable cold, mid-task, by an agent that has never seen the app.

## 1. Interview the repository, not the user

Answer these from the codebase and ask the user only for information that cannot be observed:

- **Surface:** what does a user actually touch? Web UI, CLI/TUI, desktop app, API, mobile app, or library? A repository can have several; choose the primary surface and note the rest.
- **Run:** how does the app start locally? Prefer documented commands (package scripts, Makefile, README quickstart). Record ports, environment-variable names, synthetic seed data, and authentication setup. Do not record credential values or private classroom material.
- **Drive:** how can an agent interact programmatically? Prefer existing harnesses first: Playwright/Cypress, expect scripts, PTY helpers, curl-able endpoints, debug ports. Only then choose a generic recipe such as browser/CDP, tmux/PTY, or HTTP.
- **Observe:** what evidence can be captured? Screenshots, terminal transcripts, response bodies, logs, exit codes, database state.
- **Isolate:** can two instances run side by side (ports, data directories, profiles)? Use only disposable state and synthetic media, never a user's active session or library. If isolation cannot be confirmed, report the verification as blocked.

If the checkout does not build or start, fix that first only if the task authorizes product changes; otherwise report the blocker precisely. A skill written against a broken baseline teaches incorrect steps. If an irrelevant missing asset blocks startup, any verification scaffolding must be clearly marked and removed during cleanup.

## 2. Generate the project-local skill

Write `.agents/skills/verify-<app>/SKILL.md` with YAML frontmatter (`name`, `description`) and the following sections, grounded in what repository inspection actually found. Do not leave placeholders:

- **Launch:** exact startup command and readiness signal. Reach a usable state from an empty data directory, including migrations and seed data. A process responding to a health endpoint is not necessarily ready. Include teardown. For short-lived CLIs/TUIs, build or install dependencies once, then run each drive in an isolated PTY/session.
- **Doctor:** one read-only check answering whether the instance is safe to drive: process, expected build/version, owned port, and valid auth. Run it first whenever anything looks wrong.
- **Drive:** real harness commands and selectors from this repository, not generic examples. Prefer stable handles (ARIA labels, data attributes, prompt strings, route paths) over coordinates and tab order.
- **Evidence:** what to capture and where. Exercise real user paths, not internal setters or test-only endpoints. Capture both the action and resulting state. Verify side effects (files, database rows, messages) alongside visible output. Use mocks only at existing production boundaries. Verify what dry-run/test modes actually skip rather than trusting their names.
- **Cleanup:** tear down only instances created by this verification run. Never kill by process name; stop only processes you started. Remove scratch state, never evidence. Proof artifacts must survive cleanup.
- **Helpers:** every helper script must be executable and its exact invocation documented in the skill.

## 3. Seed the feature map

Create `.agents/skills/verify-<app>/features/README.md` and one file per identifiable user-facing feature (start with the top 3–5, based on routes, commands, menus, or docs). Follow the structure in [the feature-map example](references/feature-map-example/README.md).

Each feature file must explain the behavior from the user's point of view, how to reach it, how to drive it with the harness, and what observable end state proves it works. Use exactly these four H2 sections, in order:

1. `Sub-features`
2. `How to get to it (user POV)`
3. `Driving it with <harness>`
4. `Gotchas`

If seed data lacks a required precondition, report the journey as blocked and document the reason in `Gotchas`. Never weaken a journey just to make it pass. The feature map is the maintained verification source; testing one convenient entry point is incomplete if the map lists others.

## 4. Prove the generated skill before handing it over

Run its instructions end to end once: launch, doctor, drive one mapped feature, capture evidence, and clean up. Confirm after cleanup that the evidence still exists at the named location. Run cleanup after failed attempts too, so failed iterations do not strand processes or ports.

A generated skill that has never been executed is a draft, not a deliverable. If validation used a stand-in rather than the real target, list every setup step the stand-in performed that the real target will not. Those steps remain unverified until tested against the real target.

## 5. Offer the maintenance loop

Point the user to `maintain-verification-skill` to keep the feature map accurate as the application changes. Do not invent a maintenance cadence unless asked.
