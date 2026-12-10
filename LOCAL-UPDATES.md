# FMPY27 local updates

FMPY27 checks only its local installation and packages. The startup check and **Check Local Files** both inspect FMPY27, FMSave, BepInEx, and FM View Exporter. Missing FMSave and exporter components have local install actions. Existing dependencies show no install prompt. The 1.0.20 exporter migration still runs only for that FMPY27 version.

## Install or update FMPY27

For the first transition, unpack this complete release. Copy your user config and other personal data if you choose a new folder. Older versions still use the updater they shipped with until you replace them.

For later updates, obtain a complete release/source ZIP from the maintainer and place it in `logic/vitals/updates`. Open **Updates**, choose **Check Local Files**, then **Install Local FMPY27 Update**. Restart FMPY27. The app chooses the newest staged version using the ZIP’s `VERSION` file and leaves existing configs, saves, and staged ZIPs in place.

## Release maintenance

Commit the assets under `logic/data/vitals-bootstrap` for 1.0.20 so they also reach installs still using the earlier updater. FMPY27 uses `logic/vitals` in installed copies and can receive later vitals directly in an app ZIP. Keep `VERSION`, `app.py`, and `logic/ui.py` together at the archive root or under a single top-level directory. Increment the three-part version for each new app release. For GitHub releases, push the versioned source and publish a release with a matching tag such as `v1.0.21`. The release workflow attaches an `FMPY27-v1.0.21.zip` asset and retains the RAR. A regular branch push updates source. Download the attached FMPY27 ZIP and place it in `logic/vitals/updates` on each installation you want to update. FMPY27 checks that folder during startup and when you choose **Check Local Files**.

The bundle contains FMSave wheels, BepInEx 6 build 755 loaders, the patched exporter, and the Unity 6000.3.18 cache. Python 3.12 or newer is required. On a fresh system without Qt, place compatible PySide6-Essentials and shiboken6 wheels in `logic/vitals/qt` before launching. Those Qt wheels are supplied separately by the user or maintainer.

Windows FM27 under Proton uses the bundled Windows loader. The native macOS archive is x64. Existing compatible loaders can use the included exporter. Native macOS and Linux extraction has been tested, while live native game startup still needs a smoke test.
