# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Fixed

- Report `Dry run: no changes made.` for `update --dry-run` instead of claiming the update completed.
- Treat package-managed dependency upgrades as package updates instead of local modifications: baselines record the resolved path they were taken from, and a moved package version re-baselines with an informational note.

### Changed

- Require explicit audit coverage and provisional scores when required checks are incomplete.
- Hardened state handling and maintenance locks, backup recovery, installation conflict handling, CLI option validation and MCP probing.
- Clarified supported per-command options and the backup-and-replace behavior of forced shim installation.
- Fail safely when a shim cannot be atomically replaced, leaving the existing launcher unchanged.
- Documented preservation of unmatched wildcard paths on rejected installs and `state_error` reporting for update state-write failures.

## [0.1.0] - 2026-12-08

### Added

- Portable financial UI audit orchestrator with audit, fix, verification, maintenance and design-system modes.
- External dependency manifest, discovery and maintenance tooling with backup and rollback support.
- Agent compatibility guidance, financial audit profiles, references and report templates.
- Browser inspection guidance and automated maintenance tests.
