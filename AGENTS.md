# StashRemote

Only edit, commit, push, publish, or release StashRemote in this project. Keep all file changes inside this repository and publish only to `mr-szgz/StashRemote`. If a request or screenshot belongs to another project, explain the mismatch and stop.

We track StashRemote issues in Linear.

Use mise and uv with the checked-in lockfile. Run `mise run check` before handing off changes.

Use native PySide6 widgets and qt-themes. Keep Stash Brown as the initial theme. Follow [strict-ui-text](.agents/skills/strict-ui-text/SKILL.md) for every UI change and review.

Implement only the requested primary path. Let failures surface directly. Do not catch, wrap, retry or replace failures, introduce compatibility shims or fallback behavior, or add validation for custom errors.

Consult the [Stash references](.agents/references/stash/2026-12-17/REFERENCE_INDEX.md) for GraphQL work. Test mutations with the local test server unless the user requests live changes.
