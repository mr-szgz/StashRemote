# StashRemote

A PySide6 desktop client for the Stash GraphQL API. Run these commands from the project directory.

```powershell
mise run setup
mise run start
```

Use **Instance > Add** to save a server's base URL and optional API key. Choose a server from the dropdown. Drag the tabs to reorder them. The queue and activity log refresh independently while visible, three seconds after each response.

- **Queue** groups task types by Stash's job descriptions. Filter the list, then use Ctrl+click for individual rows or Shift+click for a range. **Select all** selects visible rows. **Select done** selects visible finished, failed and cancelled jobs while they remain in the queue. Cancellation counts only selected ready and running jobs and asks for confirmation once.
- **Queue task > Scan library** loads the instance's scan defaults each time. Choose all library paths or check specific roots and subfolders. You can also enter a server path and choose **Add path**. Set a minimum modification date or a relative time window, then choose which assets to generate. Changes apply only to this scan.
- **Clean library** uses the same path picker and can skip checking ZIP contents. **Clean generated files** targets selected categories across the instance. Both open with **Dry run** checked. Clearing it requires confirmation before queueing.
- Preview, sprite and cover generation and database optimization queue immediately for the entire instance.
- **Activity** opens below the queue. Drag its title bar to move or float the dock. Reopen it from **View > Activity**. Closing the dock pauses log requests.
- **Scan & Generation** and **Scan Defaults** open as separate docks on the right. The first controls parallel tasks, previews, video checksums, hardware acceleration and thumbnail storage. The second sets the defaults for new scans. Each dock has its own **Save** and **Revert** controls. Reopen closed docks from **View**. Switching instances discards unsaved changes.
- **Plugins** lists loaded plugins. Filter by name or ID, enable or disable a plugin, queue a named task, or reload plugins on the server.
- **Theme** starts with Stash Brown. The palette uses the brown from the [Stash icon](https://github.com/stashapp/stash/blob/v0.32.1/ui/v2.5/public/stash_icon.svg). System and the bundled qt-themes presets are also available.

On Windows, settings live in `%LOCALAPPDATA%\StashRemote\settings.ini`. Keys use Windows Credential Manager through keyring. Editing the URL clears the key field. Use HTTPS for keyed connections.

## Development

Run `mise run check` for linting, formatting and local tests. Tests use temporary settings and a loopback HTTP server. For an unkeyed Stash instance, `mise exec -- uv run python scripts/check_server.py http://localhost:9999` checks all operations against the live schema and reads queue and log counts. It sends no mutations.

See the [Stash API notes](.agents/references/stash/2026-12-17/REFERENCE_SUMMARY.md).
