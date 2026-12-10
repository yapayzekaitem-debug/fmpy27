# FMPY27 local updates

FMPY27 shows an update for recognized older FM View Exporter DLLs. Close Football Manager and select **Update FM View Exporter** in **Updates**. FMPY27 shows progress and reports the result before you reopen the game.

FMPY27 checks GitHub and the local update folder when it opens. **Check for Updates** runs the same check. The app offers the newest version and asks before installing it. FMSave, BepInEx, and FM View Exporter still install from bundled files.

## Install or update FMPY27

GitHub updates reuse local files that match the release checksums and download only missing or changed files when the release server supports byte ranges. When selective downloads are unavailable, the updater can use an app-only download if the offline setup files match. Complete ZIPs remain available for fresh installations and as a fallback.

If you already installed v1.0.20, download the v1.0.21 ZIP and install it once using the local instructions below. After you restart, GitHub update detection resumes.

For later updates, obtain a complete release/source ZIP from the maintainer and place it in `logic/vitals/updates`. Open **Updates**, choose **Check for Updates**, then **Install Local FMPY27 Update**. Restart FMPY27. The app chooses the newest staged version using the ZIP’s `VERSION` file and leaves existing configs, saves, and staged ZIPs in place.

## Release maintenance

Commit the assets under `logic/data/vitals-bootstrap` for 1.0.20 so they also reach installs still using the earlier updater. FMPY27 uses `logic/vitals` in installed copies and can receive later vitals directly in an app ZIP. Keep `VERSION`, `app.py`, and `logic/ui.py` together at the archive root or under a single top-level directory. Increment the three-part version for each new app release. For GitHub releases, push the versioned source and publish a release with a matching tag such as `v1.0.21`. The release workflow attaches an `FMPY27-v1.0.21.zip` asset and retains the RAR. A regular branch push updates source. Download the attached FMPY27 ZIP and place it in `logic/vitals/updates` on each installation you want to update. FMPY27 checks that folder during startup and when you choose **Check for Updates**.

The bundle contains FMSave wheels, BepInEx 6 build 755 loaders, the patched exporter, and the Unity 6000.3.18 cache. Python 3.12 or newer is required. On a fresh system without Qt, place compatible PySide6-Essentials and shiboken6 wheels in `logic/vitals/qt` before launching. Those Qt wheels are supplied separately by the user or maintainer.

Windows FM27 under Proton uses the bundled Windows loader. The native macOS archive is x64. Existing compatible loaders can use the included exporter. Native macOS and Linux extraction has been tested, while live native game startup still needs a smoke test.
