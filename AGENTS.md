# FMPY27 release instructions

FMPY27 starts from `app.py` and keeps Python application code and tests under `logic/`.

- At startup and through **Check for Updates**, check GitHub and scan release ZIPs in `logic/vitals/updates`. Install updates only after the user confirms. Keep FMSave and the exporter setup local.
- Keep the bundled FMSave wheels, BepInEx loaders, Unity cache, and FM View Exporter DLL in release source under `logic/data/vitals-bootstrap` or `logic/vitals`. Keep user config, saves, exports, profiles, virtual environments, and staged update ZIPs out of release commits.
- For a release, bump the three-part `VERSION` and use a matching GitHub release tag such as `v1.0.21`. Regular pushes update source. Publishing the release triggers `.github/workflows/release-rar.yml`, which attaches the updater-compatible `FMPY27-v1.0.21.zip` and the RAR.
- To test a release, stage its attached ZIP in `logic/vitals/updates` and run the local update, offline dependency, and setup suites. See [LOCAL-UPDATES.md](LOCAL-UPDATES.md) for the release handoff.
