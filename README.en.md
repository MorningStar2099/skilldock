[简体中文](README.md) · **English**

# SkillDock

Manage local skills and MCP servers across AI assistants on Windows, and find past conversations and files by project.

**[Download for Windows x64 (portable ZIP)][zip]** · [Release notes][release] · [Quick start](#quick-start) · [Build from source](#project-layout-and-development)

## Quick start

1. Sign in to GitHub with an account that has repository access and download `0.1.0-private.1`. Make sure the WebView2 Runtime is installed.
2. Extract the entire ZIP to a writable location and double-click `SkillDock/SkillDock.exe`. Keep the whole `SkillDock` folder together when moving it.
3. When you're ready for SkillDock to read local records, click Refresh in the upper right to build the initial index. Press `Ctrl+K` in the skill library (技能库) to search, or pick a project in session history (会话记录).

## Screenshots

These screenshots show the SkillDock interface running in an isolated environment with fictional skills and conversations.

![Skill cards grouped by category with a source filter in the sidebar](docs/screenshots/skills.png)

**Skill library** · The badge on `chart-studio` indicates two copies with different versions. Open the card to check where each copy lives.

![Session history for three sample projects with source, update time and file count on each card](docs/screenshots/sessions.png)

**Session history** · Select the star atlas project (星河图鉴), then filter by source to find conversations with different assistants.

## Common tasks

| What you need | Where to start |
| --- | --- |
| Check skills with the same name across assistants | Filter the library by multiple copies or versions, then compare sources and content. |
| Find a file from an earlier chat | Look up the conversation by project or filter output files by type and date. |
| See which apps are running | Check installation status in Local Agents and inspect processes and tool servers in Background Tasks. |
| Reduce resource use when servers sit idle | Choose on-demand mode for eligible local scripts in MCP Management. Keep stateful servers running if they need to retain data in memory. |

## Installation and use

For the portable edition, follow the quick start above. In a source checkout with dependencies installed, double-click `start.cmd`. It launches `dist/SkillDock/SkillDock.exe` if present and falls back to `python app.py`.

The portable ZIP has SHA-256 digest `16d22b90a783a436bccb519f5e7abd63c2ada4a6b7b61a3aae9fd447e4ca8719`.

## Privacy and limitations

- Refresh reads local records that may contain sensitive information. Keep the `data` folder private and never share `data/server.json`.
- The local service binds only to loopback. MCP servers and external apps can access the network independently, and WebView2 may make system network requests. Enable only servers you trust.
- Some sources provide only summaries or an index. Cleanup can move original files, and some uninstalls are irreversible. Review the confirmation list carefully.

## User guide

### MCP management

- Select an app, Codex Desktop, the CLI or a specific Orca assistant in the sidebar. Individual settings override shared defaults. Select “跟随上级” to inherit settings again. Per-assistant assignments require local scripts with identifiable entry points. Remote servers are managed by configuration source. Built-in runtimes are protected.
- Changes take effect on the next connection. Current work continues. When you first set up on-demand mode, SkillDock briefly starts the server to cache its tool list. A lightweight connector serves that list and wakes the backend when a tool is called. The idle timer starts after the last request returns. Idle shutdown discards temporary in-memory state. Choose “常驻” for persistent processes and refresh the tool list (“更新工具目录”) after a server upgrade.
- In shared settings, select “恢复原配置” to stop managing a server and remove its overrides. Restore the original configuration before moving or removing the connector. The connector and encrypted policies live in `%USERPROFILE%\.skilldock\MCP` and run independently of the window. SkillDock uses Windows user-level encryption and does not store tool arguments or results.
- Background Tasks → Tool Servers lists connected instances. Older instances launched directly continue until the agent reconnects. Calls that bypass the connector have no activity timing.
- Building the portable edition requires the Rust MSVC toolchain and Cargo.

### Background tasks

- Opening this page takes one process sample. Refresh is manual by default. CPU figures appear from the second sample. Optional five-second sampling stops when you leave. Memory totals sum working sets and may count shared memory more than once.
- The overview groups local shell commands run by Codex in Orca by bot and chat. Individual controls require a match across session records, process creation time, command, user, parent chain and child process scope. Request an interrupt first. If the command keeps running, you can end it. Exit does not guarantee that files were saved. Orca may briefly continue to show a running status.
- Tool Servers reads local Codex, Claude and Gemini MCP configurations without changing them. You can end a verified standalone script instance. Runtimes, shared components and unidentified processes are view-only. Hosts may restart servers.
- Desktop controls request closure through the app's own window when a single main window can be verified. Managed CLIs use separate Windows Job Objects. Select a project to start, stop or restart a clean terminal. Previous commands are never replayed. Use the local trial (“本地演练”) to test the controls.
- Startup and Schedules reads data only on entry or manual refresh. Only Windows tasks with verifiable definitions for the current user can be paused or resumed. Manage in-app automations in their respective apps.
- Run `python -m unittest discover -s tests` to test the backend.

### Startup and reading

- Startup loads the last local index. There is no automatic startup scan or scheduled index refresh. Refresh in the upper right updates apps, skills, sessions and outputs. Importing, restoring or editing skills updates the affected data.
- Closing the window preserves the current page in the system tray. Click the tray icon or launch the app again to restore it. Right-click the icon and choose “退出 SkillDock” to quit.
- Sessions are grouped by project and date. Pick a recent project directly or use the dropdown for the full list. Filter files by directory, type, source and time. Enter a page number to jump directly to it.
- Questions appear on the right and replies on the left. Hover over a dot on the left to preview a question or click to jump across pages. Navigate with `Alt+↑` and `Alt+↓`, or search the question index by number or opening words. Expand long messages as needed. Tool logs start collapsed.
- Indexes and previews come from local records. Sources with only summaries or metadata cannot display full conversations.

### Management and recycle bin

- The “可删除” filter shows manageable skill copies. Select Delete to review individual sources and paths. Protected built-ins, plugins and shared links can be hidden and made visible again from the recycle bin.
- Delete sessions and files from cards or detail views, or select several at once. Workspaces and standalone outputs are kept by default. Removing an output moves the original file and affects other projects that reference it. Read-only entries can be hidden. The bin retains the last 40 batches of session and file operations. Skills and cleanup records require manual permanent deletion.
- Filter local agents by installation status. For data-only entries, preview and select directories first. Only caches and logs are selected by default. SkillDock rechecks installation status and file changes, skipping recognized credentials, links, app components and project workspaces. An undetected app may still use those files.
- The confirmation dialog shows the uninstall method. Matched desktop apps use their registered vendor uninstaller. Supported npm commands are removed by package name. Standalone Kimi and agy executables can go to the recycle bin. If the method is unclear, SkillDock opens Windows Installed Apps. Bundled commands may need to be managed in the host app. SkillDock cannot undo system or package manager uninstalls.
- Launch with `--tray` to start hidden. Run the app again or click the tray icon to open the original window.

### Browsing local data

- Local Agents separates desktop apps and CLIs. Click a program path to see how it was detected, or a skill count to filter by program. Desktop and CLI entries may share records.
- Detection checks registry entries, common launch paths, Windows app packages, PATH and npm command directories. “仅有数据” means only related directories were found, possibly after an uninstall. Unregistered portable apps and custom locations can be missed.
- Filter skills by function, source, version or favorite status. Search by name, Chinese description or source with `Ctrl+K`. Skills are grouped by name, with copies and paths listed in details. Only local directories and plugins are scanned. Marketplace suggestions and temporary downloads do not count as installations.
- SkillDock uses manifests, paths and links to distinguish built-in, plugin, shared, distributed and user-directory copies. A user directory cannot identify who installed a skill. Chinese descriptions use a local glossary and may draw on the original description for new skills. Refer to `SKILL.md` for usage.
- Available history depends on what can be read locally. Antigravity provides summaries, Orca an index, and Factory sometimes only record headers. Additional database sources are read-only. Session cleanup leaves shared databases intact.
- Manage read-only sources in their own applications. Disabling a manageable skill moves it to SkillDock's staging area. The skill write switch controls creation, enabling, disabling, distribution and version replacement. Review the confirmation list before cleaning sessions, files or workspaces, as this affects files on disk.

### Performance and updates

- The library renders only cards in and near the viewport. Use the top search box or `Ctrl+K` to search the entire library.
- Session and file counts, sizes and sort order reflect the last index. Refresh after external changes. Preview, locate and cleanup operations check the actual files.
- Long messages and tool output expand on demand. Export reads the whole conversation. If a version warning appears after a session changes, reopen it.

## Project layout and development

Preferences, staged skills, snapshots, the recycle bin and indexes live in `data` beside the launcher. Source and portable runs use separate data directories. Never share `data/server.json`.

Release `0.1.0-private.1` is based on `agent_atlas 0.1.0` and `skilldock-mcp 1.0.0`. The snapshot removes the prefilled skill glossary and personal library paths. Detection uses common installation directories, so some custom locations may need to be added manually. Skill descriptions use generic rules. The package excludes existing user data and debug symbols.

On Windows x64, install Python 3.12, stable Rust for MSVC and Visual Studio C++ Build Tools. The desktop UI requires WebView2. Run these commands in PowerShell from the project root.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m unittest discover -s tests
python scripts/build.py
```

Build output goes to `build/release/SkillDock`. Run `SkillDock.exe` from a writable directory after extraction. Keep local `data`, generated spec files and build directories out of version control.

[agent_atlas/catalog.py](agent_atlas/catalog.py) defines apps, commands and skill paths. [agent_atlas/glossary.py](agent_atlas/glossary.py) stores Chinese descriptions. App icons come from locally installed resources and LobeHub Icons PNGs. Trademarks belong to their respective owners. See [LICENSE-lucide](LICENSE-lucide) for general UI icons.

[zip]: https://github.com/MorningStar2099/skilldock/releases/download/v0.1.0-private.1/SkillDock-0.1.0-private.1-windows-x64-portable.zip
[release]: https://github.com/MorningStar2099/skilldock/releases/tag/v0.1.0-private.1
