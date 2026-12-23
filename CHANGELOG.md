# Changelog

What changed in each version of the task progress widget. The newest is at the top.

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
