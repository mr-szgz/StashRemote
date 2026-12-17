# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Added a native Qt desktop client with Stash Brown as the default theme.
- Added saved Stash instances with optional API keys stored in the system keyring.
- Added live queue and activity views with task filtering, multi-selection, and bulk cancellation.
- Added selective scans with server defaults, modification-time filters, and generation options.
- Added selective library cleanup and generated-file cleanup with dry runs enabled by default.
- Added controls for queueing preview, sprite, and cover generation, optimizing the database, and setting task concurrency.
- Added a Plugins tab with search, status filtering, enable checkboxes, plugin reload, and task submission.
- Added separate Scan & Generation and Scan Defaults docks with independent Save and Revert controls.
- Added sortable, resizable, and movable queue columns and a Cancel All action for visible tasks.

### Changed

- Moved Activity into a bottom dock that refreshes independently of the queue.
- Made the Queue and Plugins tabs draggable.

### Removed

- Removed the Parallel tasks menu item from Instance. The setting is available in Scan & Generation.
