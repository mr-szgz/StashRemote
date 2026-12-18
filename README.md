# StashRemote

A PySide6 desktop client for the Stash GraphQL API.

## Install

Both installers need internet access. On Windows x64, run `StashRemote-Windows-x64-Setup-0.3.0.exe`. Setup downloads a private Python 3.12.10 runtime, installs the locked packages from PyPI, and adds a Start menu shortcut. The desktop shortcut is optional. Uninstalling preserves preferences and credentials.

On Windows, macOS or Linux with Python 3.12 and venv support, use the Python installer. Keep the downloaded file for launching the app. On systems where the interpreter is named `python3`, use that command.

```sh
python StashRemote-Setup-0.3.0.pyz
python StashRemote-Setup-0.3.0.pyz --run
```

The virtual environment lives under the platform's StashRemote user data directory in `venv`. On Windows, use one installer type at a time because they share this environment.

Use **Help > Check for updates** to check stable GitHub releases. **Download update** verifies the matching SHA-256 file. **Quit and install** starts Windows Setup after the application exits, or runs the Python installer on macOS and Linux. Reopen StashRemote after installation.

## Run from source

Run these commands from the project directory.

```powershell
mise run setup
mise run start
```

Use **Instance > Add** to save a server's base URL and optional API key. Choose a server from the dropdown. Drag the tabs to reorder them. The queue and activity log refresh independently while visible, three seconds after each response.

- **Queue** groups task types by Stash's job descriptions. Filter the list, then use Ctrl+click for individual rows or Shift+click for a range. **Select all** selects visible rows. **Select done** selects visible finished, failed and cancelled jobs while they remain in the queue. Cancellation counts only selected ready and running jobs and asks for confirmation once.
- In **Tasks**, choose a scan or cleanup task and select **Save** to create a local draft. Generation and optimization buttons add drafts directly. Double-click a configurable draft to edit it. Select a draft and choose **Queue** to send it to Stash. Once Stash returns a job ID, StashRemote records it with the submitted settings, hides the task by default, and opens **Queue**.
- Check **Show server jobs** in **Tasks** to see locally recorded submissions for the selected instance, including jobs that have left the queue. Double-click a sent task to view its settings. In **Queue**, select a job to see its settings in **Task Details** when its ID and queue time match a local record.
- **Selected paths** shows the number of direct files and subfolders and the folder modification time recorded in Stash's index. Changes since the last scan may be missing. Unindexed folders are marked separately.
- Choose an age and use **Select modified** or **Deselect modified** to change matching paths in the expanded tree, including rows outside the viewport. **Minutes ago** includes folders marked **just now**. Collapsed descendants and unindexed paths keep their check states.
- Each task remembers its window size, position, and options per instance across restarts. Cancelling a new task keeps the form settings. Opening a draft loads its saved options, and cancelling an edit leaves the draft unchanged.
- **Tasks > Scan library** starts with the instance's scan defaults on first use. Choose all library paths or check specific roots and subfolders. You can also enter a server path and choose **Add path**. Set a minimum modification date or a relative time window, then choose which assets to generate.
- **Clean library** uses the same path picker and can skip checking ZIP contents. **Remove library entries for missing files** starts checked. Clear it for a dry run. Queueing submits the saved choice immediately.
- **Clean generated files** targets selected categories across the instance. **Dry run** starts unchecked. Deleting orphaned files requires confirmation when queueing.
- Preview, sprite and cover generation and database optimization apply to the entire instance. Select one ready or running job in **Queue** and choose **Move to Drafts** to cancel it and append a draft to **Tasks**. Stash labels all generation jobs `Generating...`, so only generation jobs tracked by this StashRemote installation can be moved. Queueing the draft starts a new job.
- **Activity** opens below the queue. Drag its title bar to move or float the dock. Reopen it from **View > Activity**. Closing the dock pauses log requests.
- **Scan & Generation** and **Scan Defaults** open as separate docks on the right. The first controls parallel tasks, previews, video checksums, hardware acceleration and thumbnail storage. The second sets the defaults for new scans. Each dock has its own **Save** and **Revert** controls. Reopen closed docks from **View**. Switching instances discards unsaved changes.
- **Plugins** lists loaded plugins. Filter by name or ID, enable or disable a plugin, queue a named task, or reload plugins on the server.
- **View > Theme** starts with Stash Brown. The palette uses the brown from the [Stash icon](https://github.com/stashapp/stash/blob/v0.32.1/ui/v2.5/public/stash_icon.svg). System and the bundled qt-themes presets are also available.

Closing the main window saves its size and position, dock arrangement and visibility, tab order and selection, and table column layouts and sorting. The layout is shared across instances and restored on the next launch.

On Windows, settings live in `%LOCALAPPDATA%\StashRemote\settings.ini`. Keys use Windows Credential Manager through keyring. Editing the URL clears the key field. Use HTTPS for keyed connections.

## Development

Run `mise run build` to create the Python installer and SHA-256 file in `dist/installer`. Windows builds also compile Setup with the per-user Inno Setup 6 compiler. See [Build This](.agents/skills/build-this/SKILL.md) and [Release This](.agents/skills/release-this/SKILL.md).

Run `mise run check` for linting, formatting and local tests. Tests use temporary settings and a loopback HTTP server. For an unkeyed Stash instance, `mise exec -- uv run python scripts/check_server.py http://localhost:9999` checks all operations against the live schema and reads queue and log counts. It sends no mutations.

See the [Stash API notes](.agents/references/stash/2026-12-17/REFERENCE_SUMMARY.md).
