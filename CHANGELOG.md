# Changelog

All notable changes to **Ableton Web Remote** are documented here.

## [v1.1.0] — 2026-12-23
### Fixed
- **Play Start Marker sync (`song.start_time`):** Jumping to a locator, nudging bars, or rewinding now moves both Ableton Live's Play Start Marker (the green triangle) and the arrangement playhead — so Play, Record (including Count-In), and Spacebar inside Live always start from the exact locator.
- **Locator delete & move reliability:** Multi-tick cue deletion and movement so Live 12 registers the cue-at-playhead cleanly before toggling or renaming.
- **Removed synthetic Pause/Resume mode:** Transport now matches Ableton Live natively (`PLAY` / `STOP`), eliminating state conflicts with locators and recording.

### Added / Changed
- **Auto-Loop toggle** on the Locators panel (replaces `Jump & Play`): when enabled, tapping any locator automatically sets the loop brace to that section and turns Loop on.
- **Tap active locator to play:** Tapping the currently active locator while stopped starts playback immediately.
- **Combined `STOP` / `START` button:** Shows `STOP` while playing and `START` (rewind to Bar 1) when stopped, making the primary transport row a cleaner 3-button layout.
- **Versioning & Release Updaters:** Version is now shown in the QR modal and Ableton status bar; `mac/Update.command` and `windows/Update.bat` now pull the latest tagged GitHub Release.
- Updated `README.md` and `Quick-Start-Manual.pdf` (Page 2).

## [v1.0.0] — 2026-12-20
- Initial public release: embedded HTTP/SSE server inside Ableton Live 12 (macOS & Windows), auto-opening QR code, transport & recording with 2-tap Scrap Take, Arrangement Locators, Loop Control Strip, Track/Group Mixer with One-Tap Group Arm, and printable 2-page Quick-Start Manual.
