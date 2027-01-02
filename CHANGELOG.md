# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.54.0] - 2027-01-02

### Added

- Restored open Quick Tag tabs after restart or an instance switch, including their order, active tab, performer, search text, path filter and individual schedules. Only enabled searches on the active instance resume.
- Remembered the last automatic search setting and interval for new tabs separately for each Quick Tag tool and Stash instance.

## [0.53.0] - 2027-01-02

### Added

- Added Open in New Performers Tab and Launch Performer to Recent Performers. Each new tab keeps its own search and selection.
- Added Edit Performer to Recent Performers, performer grids, Quick Tag, Details, History and log menus. Changes to names, aliases and tags appear in open views without changing recency or Added Date.

### Removed

- Removed the rank column from Recent Performers. The list still shows the most recent performers first by default.

## [0.52.0] - 2026-12-31

### Added

- Added Date Created, Last Modified and Added Date to Recent Performers. Added Date stays blank for older entries with no recorded date.
- Added Fetch Data to Recent Performers to load or refresh scene and image counts for everyone listed.

### Changed

- Extended Stop to tagging in both Quick Tag tabs. The current batch finishes, confirmed matches disappear and unprocessed matches stay available without a new search.

## [0.51.0] - 2026-12-31

### Added

- Stop a manual or scheduled search in either Quick Tag tab without losing displayed results or interrupting other tabs.
- Activity → Errors shows the original Stash log entries for OSHash fingerprint failures on non-readcloser files. Tools → Errors shows the cause, filename, server path and mapped path for each occurrence.

### Changed

- Both Quick Tag tabs now remove successfully tagged matches without searching again. Other matches, filters, scroll position and the automatic search schedule stay in place.

## [0.50.0] - 2026-12-31

### Added

- Added a Recent Performers dock with sortable, resizable columns. Use the buttons or right-click menu to remove selected entries or clear the active instance’s recent list.

## [0.49.0] - 2026-12-31

### Added

- Added Quick Tag Recent Performers under Tools. Search recent names and aliases together, then add only the selected performers to each scene.
- Added optional timed searches and a filtered match count to each Quick Tag Recent Performers tab. Background searches preserve matching selections and never apply tags.

## [0.48.0] - 2026-12-30

### Added

- Added the number of scenes matching the path filter to each Quick Tag Scenes tab title.
- Added optional automatic searches for each Quick Tag Scenes tab. Background searches keep the previous results visible and preserve selections that still match.

## [0.47.0] - 2026-12-23

### Added

- Added a Refresh button beside the Queue filter to check the active server immediately.

### Fixed

- Kept queue polling and idle detection from stalling after a queue request finished without an update.

## [0.46.0] - 2026-12-23

### Added

- Added an Auto checkbox for each task template. Choose how long the queue must stay idle, or run hourly, every six hours, or daily at a local time.
- Saved automation settings and scheduled run times per instance. While StashRemote is running, enabled templates queue on the active instance without changing tabs or selection.

### Fixed

- Fixed a crash when capturing the Task Templates dock with an empty Details preview.

## [0.45.0] - 2026-12-23

### Changed

- Moved Task Templates into a resizable dock beside Details. Reopen it from View or create a draft from any tab.

## [0.44.1] - 2026-12-22

### Changed

- Moved elapsed time beside the percentage inside the Instance progress bar. The bar and latest task message each occupy half the row.

## [0.44.0] - 2026-12-22

### Added

- Click the running task in the Instance dock to show Activity and select the matching log entry for that run.

### Changed

- The progress bar uses at least half the running task row. Long messages stay on one line and leave the elapsed time visible.

## [0.43.0] - 2026-12-22

### Added

- Details links matching recent performers by name or alias across server and mapped paths. Click a name to select the performer or right-click to open Quick Tag.
- Stash Logs, Task Logs and History now offer **Open in Performers** alongside **Quick Tag** for each match.

## [0.42.0] - 2026-12-22

### Added

- Select multiple ready drafts with Ctrl or Shift and queue them together in display order. Each draft keeps its settings and job ID.
- Clear **Automatically move to the Queue tab** to stay on Tasks after submitting drafts.

## [0.41.1] - 2026-12-22

### Fixed

- Prevented Details from queuing a server request for every selection when browsing faster than the server could respond. After the active lookup finishes, Details fetches the latest selection.

## [0.41.0] - 2026-12-21

### Added

- Added **Follow** to History and replaced **Scroll to Top** in Stash Logs and Task Logs. Each view independently selects the newest matching entry and updates Details when active. Scrolling away turns Follow off.

## [0.40.0] - 2026-12-21

### Added

- Added navigation from task notifications to the exact run in Queue or, after it leaves Queue, to filtered Task Logs. Use **Show All Tasks** to clear the run filter.

### Changed

- Updated start and completion notifications to show the task and instance, with scope at start and elapsed time and results at completion when available.

## [0.39.0] - 2026-12-21

### Changed

- Activity History loads saved paths in batches as you scroll. Sorting, filters and Clear History apply to all matching records in the current instance.
- History updates individual paths as activity arrives and keeps selected previews available while browsing. Mapped paths are indexed in small batches when needed.

## [0.38.0] - 2026-12-21

### Changed

- Stash Logs displays up to 1,000 rows and updates changed rows while preserving selection and scroll position. History still receives the full feed.
- Task Logs processes message bursts in batches and keeps the latest 1,000 entries in order, including repeated messages.

## [0.37.0] - 2026-12-21

### Added

- Added **Filter by path** to each **Quick Tag Scenes** tab. It checks every file in each scene locally and limits selection and tagging to visible results.
- Added recent path suggestions per instance. Path filters and performers keep separate histories with a shared limit.

## [0.36.0] - 2026-12-19

### Changed

- Made every **Quick Tag Scenes** launch open a new tab, even for the same performer. Each tab keeps its search, results and scene selections when you switch or close other tabs.
- Moved search and tagging progress from **Activity** into the corresponding **Quick Tag Scenes** tab.

## [0.35.0] - 2026-12-19

### Added

- Added **Pause** and **Resume** to **Smart Scan Library** and **Smart Clean**. While paused, **Save** creates a draft from the matches found so far and ends the search without running the task.

### Changed

- Renamed **Save draft** to **Save** in both smart task dialogs.

## [0.34.0] - 2026-12-19

### Added

- Added performer portraits above the properties in **Details** for **Performers** and **Quick Tag Scenes**.
- Added folder artwork previews for mapped folders selected in **History**, **Paths**, **Stash Logs** and **Task Logs**. StashRemote looks directly inside the folder for a Windows-readable image named `folder`, ignoring capitalization and the file extension.

## [0.33.0] - 2026-12-19

### Added

- Added **Search in Performers** to **Quick Tag Scenes**. It opens the Performers tab and searches for the text in the performer field.
- Added **Open in Browser**, **Copy Name** and **Copy Search** to the Performers grid and recent performers in Quick Tag Scenes. **Copy Search** includes the name and aliases in the same order as the scene search.

## [0.32.0] - 2026-12-19

### Added

- Added live progress to **Smart Scan Library** and **Smart Clean** while finding draft paths. Both dialogs show elapsed time, the current path, folders checked, distinct matches and an estimated time remaining when the total and rate are known.

## [0.31.0] - 2026-12-19

### Added

- Added **New** beside **Search performers** in the **Performers** tab. It uses the same duplicate check and aliases as **Quick Tag Scenes**, then refreshes the list and selects the new performer.

## [0.30.0] - 2026-12-19

### Added

- Added **Copy Path…** to **Stash Logs**, **Task Logs**, **History**, **Details** and **Paths**. Choose a server path or its mapped local path, including individual paths in a group.

### Changed

- Made **Open in Explorer** available in all five views for mapped paths. It opens mapped folders directly and selects mapped files without opening them.

## [0.29.0] - 2026-12-19

### Added

- Added **New** beside **Search performers** in **Quick Tag Scenes**. It checks for an existing full name, creates the performer with underscored and space-free aliases, and selects them for tagging.

## [0.28.0] - 2026-12-19

### Added

- Added a sortable **Paths** column before **Recent Log** in **Queue**. Empty path lists show `0`. Tasks without a paths property leave the cell blank.
- Added live progress, the latest log entry and elapsed time for the longest-running task to the **Instance** dock.

### Changed

- Reset the saved **Queue** column layout for the new column order.

### Fixed

- Kept image previews in **Details** from collapsing when the **Instance** dock expands.

## [0.27.0] - 2026-12-19

### Added

- Added separate Windows sound choices and a **Test** button for **Task started** and **Task completed** notifications.

### Changed

- Placed each notification and its sound controls on one row in **Application Settings**.

## [0.26.1] - 2026-12-19

### Fixed

- Fixed missing previews in **Details** when selecting mapped images and videos in **Stash Logs** and **Task Logs**.

## [0.26.0] - 2026-12-19

### Added

- Made every column in **Stash Logs**, **Task Logs**, and **History** resizable and draggable. Each tab remembers its column widths and order across restarts.

## [0.25.0] - 2026-12-19

### Added

- Added the **All Performers** dropdown to **Stash Logs** and **Task Logs**. Each tab filters independently by recent performer names and aliases in server and mapped paths.
- Made **Activity** tabs draggable and saved their order across restarts.

### Changed

- Updated **Copy Output** to copy only visible log rows when a performer filter is active.

## [0.24.0] - 2026-12-18

### Added

- Added **Server Path** and **Mapped Path** columns to **Stash Logs** and **Task Logs**. Both tabs use the same path detection as **History** and update when mappings change. **Copy Output** includes both columns.

### Fixed

- Fixed **Stash Logs** clearing the selected row and reprocessing paths when a poll returned unchanged entries.

## [0.23.0] - 2026-12-18

### Added

- Added right-click menus to **Stash Logs** and **Task Logs** with **Refresh**, **Copy Output**, **Clear Output**, and **Scroll to Top**. Use **Reveal in File Explorer** for mapped paths and **Quick Tag** for matching recent performers.

### Changed

- Grouped **Recent Logs** in task properties under a row that starts collapsed. Expand it to see up to ten entries, newest first. This display limit leaves saved task logs unchanged.

### Fixed

- Fixed **Task Logs** losing its scroll position on refresh and its column order between sessions.

## [0.22.0] - 2026-12-18

### Added

- Added **Task Logs** to **Activity**. StashRemote saves the latest 1,000 task messages per instance and server, even while you use other tabs. Paths in these messages also appear in **History**.
- Added **Help > About** with the app version, project link, and dependency credits.

### Changed

- Renamed **Logs** to **Stash Logs** and **Subtask** to **Recent Log** in the queue and task details.

## [0.21.1] - 2026-12-18

### Changed

- Updated **Details** to request mapped image previews directly from File Explorer's shared thumbnail cache at a size based on the dock width and display scaling.

## [0.21.0] - 2026-12-18

### Added

- Added a draggable splitter between the preview and properties in **Details**. Images and videos resize to fit, and StashRemote remembers the splitter position between sessions.

## [0.20.0] - 2026-12-18

### Added

- Added **Refresh** to **Logs** to reload the latest entries from the server, including entries hidden by **Clear Output**.

### Fixed

- Fixed **Logs** and **History** updates stopping when the **Activity** dock was hidden or the window was minimized to the tray.
- Fixed log polling stopping when StashRemote could not display a response.

## [0.19.0] - 2026-12-18

### Added

- Added video playback at the top of **Details** for mapped videos selected in **History**. Videos open paused with play, pause, and scrubber controls.
- Added recent performers to **Quick Tag Scenes**. Click **Search performers** to see recent selections or type a name or alias to narrow the list.
- Added a recent performer limit of up to 100 per instance and **Clear Recent Performers** in **Application Settings**. Changing an instance's server URL clears its recent performers.
- Added a performer filter to **History** that matches names and aliases in server and mapped paths. **Clear History** clears only entries matching both the performer and type filters.
- Added **Quick Tag** to the **History** context menu for paths that match recent performers. Choose a performer to open **Quick Tag Scenes** and search for scenes.

## [0.18.0] - 2026-12-18

### Added

- Added **File > Application Settings** with separate system notifications and optional sound for task starts and completions. Notifications work on any tab and while minimized to the tray.
- Added a closable **Tools > Instances** tab. Double-click a server URL or masked API token to edit it, or click **Add** and press Tab to move between fields.
- Added performer aliases and scene files, tags, and performers to **Details** when selecting items in **Performers** and **Quick Tag Scenes**.

### Changed

- Moved the instance selector and **Launch** to a movable dock at the top of the window. Added an **Instance Settings** button next to **Launch**.
- Moved **Clear Modification Date Cache** to **Instances**. It clears cached file and folder dates for the selected instance.
- Updated **Details** to show lists as numbered rows with a total count. Long values now show both ends and reveal the full text on hover.
- Shortened lists in **Queue**, **Tasks**, and **Quick Tag Scenes** to the first item and a count of additional items.

### Removed

- Removed the **Refresh** button and separate instance management menu actions.

## [0.17.0] - 2026-12-18

### Added

- Added sorting to **Performers**. The tab opens with the most recently modified performers first.
- Added automatic paging after the first **Load More** click in **Performers**. Scrolling to the bottom loads the next 40 results.

### Fixed

- Fixed **Clear History** so it clears only entries matching the selected filter. Cleared entries stay cleared after restarting the app.

## [0.16.1] - 2026-12-18

### Fixed

- Fixed duplicate tray icons when opening StashRemote more than once. Reopening the app now restores the existing window.

## [0.16.0] - 2026-12-18

### Changed

- Moved **Task Templates** below the draft list and buttons in **Tasks**. Removed the separate dock and its **View** menu entry.
- Updated **Save as Task Template** to focus the saved template. **Create Task** selects and focuses the new draft.

## [0.15.0] - 2026-12-18

### Added

- Added **Add Mapping** to the folder menu in **Paths**. The **Valid** column shows whether server and computer folders have matching subfolders.

### Changed

- Moved **Plugins**, **Paths**, and **Performers** to **Tools** as closable tabs. Only **Queue** and **Tasks** open at startup.
- Combined **Scan & Generation** and **Scan Defaults** in **Instance > Settings** with shared save and reset controls.
- Updated **Quick Tag Scenes** to show paths, dates added, tags, and performers in sortable, movable columns.

### Fixed

- Fixed rapid task duplication overwriting an existing draft when two saves shared a timestamp.

## [0.14.0] - 2026-12-18

### Added

- Added **Performers** after **Paths** with Stash search and a portrait grid.
- Added **Quick Tag Scenes** under **Tools** and **Quick Tag Performer** to the portrait menu. Search by name and aliases, edit the query, and add the performer to selected scenes across pages. Scenes that already include the performer stay hidden.
- Added progress for scene searches and batch tagging above the **Activity** tabs.
- Added **History** to **Activity** with recent paths from each instance’s logs, file details, local previews, and **Reveal in File Explorer** for mapped paths.
- Added **Smart Scan Library** and **Smart Clean** drafts for folders modified within a date range.

### Changed

- Shared cached modification dates across **Paths** and task drafts, including mapped local files. Added **Clear Cache** to discard saved dates.

### Fixed

- Updated Windows shortcut icon paths when the artwork changes to prevent stale icons after upgrades.

## [0.13.0] - 2026-12-18

### Added

- Added **Minimize to Tray** to the **View** menu. It’s enabled by default and remembers your choice between sessions.

## [0.12.1] - 2026-12-18

### Fixed

- Fixed **Paths** going blank and Stash logging GraphQL errors when folders lack modification dates. The tree stays visible while dates load and shows a message when no paths match.

## [0.12.0] - 2026-12-18

### Added

- Added a filter to **Paths** for folders modified minutes, hours, days, or weeks ago. Parent folders stay visible when a descendant matches. **All Paths** is the default.
- Added **Collapse All** below the path tree and **Collapse** and **Expand** to the right-click menu for individual folders.

## [0.11.0] - 2026-12-18

### Added

- Added **Expand to favourites** to **Paths** to reveal favourite folders inside collapsed branches.

### Changed

- Gave favourite paths green filled stars and other paths dim grey outlines, including on selected rows.
- Named new task templates by task type and date, with a number for duplicates saved on the same day.

### Fixed

- Fixed task templates losing selected paths and **Modified since** dates. Both settings are now editable in templates. Recreate older **Scan library** and **Clean library** templates from the original tasks because earlier versions omitted the paths.

## [0.10.0] - 2026-12-18

### Added

- Added `--no-profile` to start with default settings and keep settings and API keys in memory until exit.
- Added linked screenshots of all four tabs to the README.

## [0.9.0] - 2026-12-17

### Added

- Added **Favourite Paths** to the modification age filter in **Scan library** and **Clean library**. Select or deselect matching favorites even inside collapsed or unopened folders. **Visible Paths** remains the default.

### Changed

- Moved **Select favorites** to the start of the row and placed both filters before **Select modified** and **Deselect modified**.

## [0.8.0] - 2026-12-17

### Added

- Added a **Paths** tab for browsing server folders and a **Path Details** dock showing file counts, subfolder counts, and modification times.
- Added per-instance favorites. Star one or more paths from the context menu or **Path Details**.
- Added **Select favorites** to **Scan library** and **Clean library**. It keeps existing selections and includes favorites in collapsed folders.

## [0.7.0] - 2026-12-17

### Added

- Added two **Queue** filters. **Server Only Tasks** shows jobs without saved settings. **No Server Tasks** shows jobs with saved settings.

### Changed

- Renamed the default **Queue** filter from **All task types** to **All Tasks**.

## [0.6.0] - 2026-12-17

### Added

- Added a **Create a Start Menu shortcut** checkbox to the Windows installer. It’s selected by default.
- Added **Duplicate** and **Delete** to the **Tasks** tab. Deleting a submitted task’s local settings leaves the server job intact.
- Added a **Task Templates** dock for saving, editing, and deleting reusable settings per instance. **Create Task with Template** opens **Tasks** and selects the new draft.
- Added **Save as Task Template** to the **Tasks** context menu. Templates keep relative time filters and omit paths, fixed dates, and job details.

## [0.5.0] - 2026-12-17

### Added

- Added minimize to system tray with **Show StashRemote** and **Quit** actions. Closing the window still exits the app.
- Added settings for selected drafts and submitted jobs to **Task Details** on the **Tasks** tab.

## [0.4.1] - 2026-12-17

### Changed

- Shortened labels in **Clean generated files** and removed tooltips that repeated folder paths.
- Linked to StashApp and its documentation in the README.

### Fixed

- Fixed excessive spacing between checkboxes in **Scan library**, **Clean library**, and **Clean generated files**. When selecting paths, resizing the dialog now gives extra space to the folder list.

## [0.4.0] - 2026-12-17

### Changed

- Replaced **Move to Drafts** with **Duplicate** in Queue. It leaves the original job untouched and selects a new draft in Tasks using saved settings or the task’s defaults.
- Renamed **Cancel Selected Task** to **Cancel**. The button shows the selection count when multiple jobs are selected.
- Updated the app, Windows installer, and shortcuts with the new StashRemote icon.
- Centered the README title and description beneath the teal Wi-Fi box logo.

## [0.3.1] - 2026-12-17

### Changed

- Applied the StashRemote icon to the app, Windows installer, shortcuts, and Installed apps entry.
- Simplified the README to the StashRemote logo, title, and a one-line description.

## [0.3.0] - 2026-12-17

### Changed

- Changed Clean library to remove library entries for missing files by default. Queueing now applies the saved choice without confirmation. Clear **Remove library entries for missing files** for a dry run.
- Turned off **Dry run** by default for Clean generated files. Deleting orphaned files still requires confirmation.
- Moved saved task settings from the Queue context menu to Task Details. Select a matching job to see its settings.

## [0.2.0] - 2026-12-17

### Added

- Added a Tasks tab to save, edit, and queue local drafts for each Stash instance.
- Added Move to Drafts to cancel a ready or running database optimization or a generation job tracked by StashRemote and append it to the draft list.
- Added indexed item counts and relative modification times beside folders in the scan and cleanup path pickers.
- Added Select modified and Deselect modified to check or uncheck visible folders by modification age.
- Added Show server jobs to reveal submitted tasks and their server IDs in Tasks.
- Added View task settings to inspect locally saved settings from Tasks or the Queue context menu.

### Changed

- Replaced the Queue Task menu with individual buttons on the Tasks tab.
- Made each task dialog remember its size, position, and last settings per Stash instance across restarts.
- Made Save always create or update a local draft and moved Queue to the Tasks list.
- Changed generation and optimization buttons to create drafts directly.
- Simplified the default Tasks list to show only Task and Paths.

## [0.1.0] - 2026-12-17

### Added

- Added a native Qt desktop client with Stash Brown as the default theme.
- Added saved Stash instances with optional API keys stored in the system keyring.
- Added a Launch button to open the selected instance in the default browser.
- Added automatic restoration of window geometry, docks, tabs, column layouts, and sorting.
- Added a Task Details dock with timestamps, subtasks, and errors.
- Added controls to copy or clear Activity output and scroll to the top.
- Added live queue and activity views with task filtering, multi-selection, and bulk cancellation.
- Added selective scans with server defaults, modification-time filters, and generation options.
- Added selective library cleanup and generated-file cleanup with dry runs enabled by default.
- Added controls for queueing preview, sprite, and cover generation, optimizing the database, and setting task concurrency.
- Added a Plugins tab with search, status filtering, enable checkboxes, plugin reload, and task submission.
- Added separate Scan & Generation and Scan Defaults docks with independent Save and Revert controls.
- Added sortable, resizable, and movable queue columns and a Cancel All action for visible tasks.
- Added a cross-platform Python installer and Windows x64 Setup with a private Python runtime.
- Added GitHub update checks, downloads, SHA-256 verification, and installation from the Help menu.
- Added a build script and project skills for building installers and publishing releases.

### Changed

- Moved Activity into a bottom dock that refreshes independently of the queue.
- Replaced the queue's Added column with a live Duration column.
- Made the Queue and Plugins tabs draggable.
- Moved theme selection to View > Theme and added an Apply button.

### Removed

- Removed the Parallel tasks menu item from Instance. The setting is available in Scan & Generation.
