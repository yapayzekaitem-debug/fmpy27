# FMPY27

Football Manager 2027 scout tool. Works on Windows, macOS, and Linux.

Self-contained tool that uses almost zero system resources.

FMPY27 checks updates from local files only. Put a newer FMPY27 release or source ZIP in `logic/vitals/updates` and open **Updates** to install it. Missing FMSave and BepInEx components install from `logic/vitals`. Put compatible PySide6-Essentials and shiboken6 wheels in `logic/vitals/qt` if Qt needs to be installed. The FMPY27 1.0.20 update also applies the `Unique ID` exporter fix once to recognized older installations. Restart FM27 to load the replacement DLL.

## Requirements

You need Python 3.12 or newer: https://www.python.org/downloads/

On Windows, check "Add python.exe to PATH" during installation, then run app.py.

![](docs/screenshots/01_players_scouting_oled.png)
![](docs/screenshots/02_player_side_panel_oled.png)
![](docs/screenshots/03_player_statistics_attributes_oled.png)
![](docs/screenshots/04_player_statistics_radar_oled.png)
![](docs/screenshots/05_statistics_leaderboard_oled.png)
![](docs/screenshots/06_statistics_scatter_plot_oled.png)
![](docs/screenshots/07_clubs_overview_oled.png)
![](docs/screenshots/08_club_detail_squad_oled.png)
