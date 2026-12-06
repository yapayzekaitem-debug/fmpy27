# FMPY27 (FM27 Self-Contained Analyzer)

Root folder stays minimal with only `app.py` and `logic/`. All runtime code, self-contained CSV exports (`logic/exports/`), visual guide slides & bundled 1-column FM27 view (`logic/guide/`), data, tests, and virtual environment live inside `logic/`.

## Quick Start (Windows, macOS, Linux)

- **Windows:** Double-click `app.py` or run `python app.py`
- **macOS / Linux:** Run `python3 app.py` (automatically bootstraps `logic/.venv` from `logic/requirements.txt` and launches the native PySide6 desktop UI)

On first run, the **Setup & Guide** wizard opens automatically (and can be reopened anytime via the **Setup** button in the top bar):
1. **OS & Paths:** Auto-detects or lets you pick your FM27 `games` folder (Windows, macOS, or Linux Steam/Proton) and uses the self-contained `logic/exports/` subfolder for CSV imports.
2. **BepInEx Exporter (`FM View Exporter`):** Step-by-step OS install guide plus a 1-click config writer that configures `de.electrohugin.fmviewexporter.cfg` (`OutputFolder` -> `FMPY27/logic/exports`, `Formats = CsvOnly`, `ScanColumns = false`, `Export = F8`, with automatic `Z:\...` mapping on Linux/Proton).
3. **Visual CSV Export Guide (6 Annotated Steps):** Interactive step-by-step screenshots with arrows & callouts showing how to install & load the bundled 1-column `Unique ID` view (`FOREXPORTPLAYERDATABASEUIDONLY.fmf`), slice searches below `10,000` players, press `F8`/`F9`, and merge slices live in **Import CSV**.

## Verification

```powershell
.\logic\.venv\Scripts\python.exe -B -m unittest discover -s logic\tests -v
```
