---
name: maintain-verification-skill
description: "Keep a project's verification skill and feature map accurate as the application changes. Use after product changes that may affect mapped user-facing behavior, or when asked to audit the verification skill."
disable-model-invocation: true
---

# Maintain a verification skill

> Adapted for ClassCue-AI from [Cursor's pstack maintain-verification-skill](https://github.com/cursor/plugins/blob/aa9d1dfec8a1e0a24e6cd71fb4f85d8ce66e75cb/pstack/skills/maintain-verification-skill/SKILL.md). The upstream MIT notice is included in [LICENSE](LICENSE).

A feature map becomes stale as the application changes. This workflow keeps the project-local verification skill and its feature map aligned with the real application. The unit of rigor is the feature: inspect every feature file and exercise every mapped feature live, without turning every sentence into a separate test.

## Outcomes

Choose one outcome and state it clearly:

- **clean** — every feature received source and live coverage; no corrections are needed. No branch or PR.
- **changed** — one PR contains proven documentation, harness, or feature-map corrections.
- **blocked** — coverage could not finish or a proven correction could not be shipped safely. Explain the blocker.

## Edit scope

Only edit the verification skill's own directory (`SKILL.md`, `features/`, and harness scripts it owns). Never edit product code during a maintenance run. A behavior that no longer matches the application is either documentation drift (correct the map) or a product regression (report it; do not hide it by changing documentation).

## Maintenance pass

### 0. Locate the target

Find the project-local verification skill: a skill with launch/drive instructions and a feature map, usually under `.agents/skills/verify-*/`. If several candidates exist, ask which one. If none exists, stop and point to `create-verification-skill` rather than inventing a target.

### 1. Index hygiene

Read the feature-map README and inspect sibling files. Fix missing, extra, duplicate, or dead index entries. Keep this lightweight; do not generate an unrelated inventory.

### 2. Source review

Use one read-only subagent per feature file when subagents are available. Each should explain how the user-facing feature works from source, identify likely documentation drift with file/line evidence, and return one concise live-verification recipe. Subagents must not drive the app or edit files.

Expected return: feature summary, source entry points, likely drift (or none), and one verification recipe. If subagents are unavailable, perform the same read-only review sequentially and state that limitation.

### 3. Reconcile

Ensure every feature file has a source review. Merge overlapping recipes into as few app states as practical. Spot-check cited drift; do not re-prove claims that remain supported. Inspect recent changes for user-facing surfaces missing from the feature map, and cite concrete source paths before adding them.

### 4. Live pass

A live pass is required even when source looks clean.

- The coordinator owns all application driving.
- Use disposable state and synthetic media only; do not publish private evidence or credentials.
- Follow the verification skill's launch model: one long-lived instance driven serially for servers/UIs, or a fresh isolated session per drive for short-lived CLIs.
- Exercise every mapped feature at least once.
- Run the read-only doctor check before the first drive, after any surprising failure, and on each fresh isolated session.
- If the UI is wedged while the process appears healthy, reset to a known state or relaunch rather than continuing blindly.
- Preserve captured evidence through every cleanup and verify it still exists at its documented location.
- Clean up all processes and scratch state created by each drive. Do not terminate a shared instance that the run did not start.
- A feature is `verified-unreachable` only when the concrete prerequisite (authentication, entitlement, OS, external state) and attempted route are recorded. If the map omitted that prerequisite, correct the map.
- Any harness fix must itself be re-driven live before it ships.

### 5. Triage

- Incorrect or missing user-facing description → documentation drift; fix the feature map.
- Working behavior the harness cannot drive → harness gap; fix the harness and re-run the affected feature.
- Application behavior that is actually broken → product gap; report it separately and do not patch product code in this PR.

### 6. Ship or stop

For **changed**, open one PR containing only proven verification documentation, feature-map, or harness corrections. Re-read every changed file before shipping.

For **clean** or **blocked**, do not create a PR. Report the outcome and coverage honestly.

Keep concise run notes (features covered, unreachable prerequisites, confirmed drift, outcome) in a scratch location; do not commit transient run notes.
