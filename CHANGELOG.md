# Changelog

## [Unreleased]

### Added

- Package the Linear workflow as Crewtool in personal marketplaces for Codex and Claude Code.
- Add a per-checkout opt-in, reuse existing legacy checkpoints, and provide a Guarded npm profile for compatible GitHub repositories.
- Bundle the Report Issue and Project Refine skills for both clients, preserving approval before filing and read-only refinement.

### Fixed

- Let exact-version approval of a revised brief start unpublished rework directly, skipping verification of the superseded implementation.
- Bound workflow retries across runner input changes, stop at the failed phase, and reuse completed reviews and verification during recovery.
