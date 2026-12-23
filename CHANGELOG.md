# Changelog

What changed in each version of the task progress widget. The newest is at the top.

## v0.3.1 (2026-12-23)

Safety and reliability fixes, many found in an outside code review.

- **Safer updates.** The widget only installs an update by itself when GitHub gives a checksum and the download matches it. It also checks that the download looks exactly like a real release before running anything. Otherwise it just offers the release page.
- **Your old version is kept.** The installer checks Claude's settings and the new files before changing anything, keeps the previous version as a backup folder, and writes Claude's settings safely (a temporary copy first, with a backup). A failed update is much less likely to leave you with a broken widget or broken settings.
- **Updates keep your choices.** If you removed the startup shortcut, the desktop shortcut, or the terminal hooks, an update doesn't add them back. This also applies to the update from v0.3.0.
- **Other hooks are left alone.** Installing or uninstalling now removes only this widget's own hooks, even when they share a group with other hooks in your Claude settings.
- **Sessions that need you come first.** Waiting sessions are listed first, then working ones, then finished ones. With more than 8, a "+N more" line says how many are hidden and how many of those need you.
- **No false "finished" chime.** A session only counts as finished when Claude reports that the turn ended. If the Claude app hangs or closes, the line just disappears.
- **Steadier display.** One broken session file no longer stops every bar from updating, and lines no longer flicker while a file is being written.
- If an update fails, the widget now says why and where the log file is.

## v0.3.0 (2026-12-23)

- **No more freezing with lots of sessions.** The widget used to re-read every session file 20 times a second and scan all of Claude's session files every 10 seconds, and the window froze while it did. Now it only re-reads a file when that file changes, and the big scan runs in the background, so the widget stays smooth however many sessions you have.
- **Update notices.** The widget checks for a new version every few hours. When one comes out, an **Update** button appears in its header, along with a note about what's new. Click **Update now** and it downloads and installs the update by itself, then reopens. You can also pick **Later** or **Skip this version**.
- **Changelog.** After an update, a short "what's new" note opens. You can read every version's notes any time from the right-click menu (**What's new**).
- The header now counts every busy session, including ones beyond the 8 lines the widget shows.

## v0.2.2 (2026-11-25)

- The widget plays its own sounds instead of the Windows alert sounds: a rising "ding-DING" when a session needs you, and a soft chime when one finishes. You can turn them off in the right-click menu.

## v0.2.1 (2026-11-24)

- The right-click menu ends with an **About** item that shows the version and opens the project page.

## v0.2.0 (2026-11-24)

- No Python needed: the download includes `TaskProgressWidget.exe`.
- Sessions that need you turn amber: when Claude asks you a question, when a turn ends on a question, or when a permission prompt is waiting.
- Claude Code in a terminal shows up too, marked with ›.
- Click a line to jump to that session in the Claude app.
- Right-click for settings: sounds, light or dark theme, and resetting size and position.
- It remembers where you put it.

## v0.1.0 (2026-11-21)

- First release: a floating window with one progress bar per busy Claude session.
