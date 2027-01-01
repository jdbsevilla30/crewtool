# Changelog

## [Unreleased]

### Added

- Separate exact plan approval from execution with `approve-only` and `implement`. Keep `approve` for an explicitly combined decision.
- Add durable pause, cancellation and cumulative ticket budgets with explicit extensions and bounded worker and archive supervision.
- Package the Linear workflow as Crewtool in personal marketplaces for Codex and Claude Code.
- Add a per-checkout opt-in, reuse existing legacy checkpoints, and provide a Guarded npm profile for compatible GitHub repositories.
- Bundle the Report Issue and Project Refine skills for both clients, preserving approval before filing and read-only refinement.

### Fixed

- Preserve applicable archive retries across revisions, verify active worker guidance and keep correction charges across approvals.
- Count distinct blockers for routing, separate tracker metadata from scope changes and require an exact specification export for a recorded filing.
- Let exact-version approval of a revised brief start unpublished rework directly, skipping verification of the superseded implementation.
- Bound workflow retries across runner input changes, stop at the failed phase, and reuse completed reviews and verification during recovery.
