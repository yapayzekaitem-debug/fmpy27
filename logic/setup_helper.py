# language: Python 3.11+, file: logic/setup_helper.py, target: Cross-platform OS path detection, BepInEx FM View Exporter config, and tutorial video helper
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

LOGIC_DIR = Path(__file__).resolve().parent
APP_ROOT = LOGIC_DIR.parent
DEFAULT_EXPORTS_REL = "logic/exports"
GUIDE_DIR = LOGIC_DIR / "guide"
SLIDES_DIR = GUIDE_DIR / "slides"
VIEWS_DIR = LOGIC_DIR / "views"
UID_VIEW_FILENAME = "FOREXPORTPLAYERDATABASEUIDONLY.fmf"
UID_VIEW_SRC = VIEWS_DIR / UID_VIEW_FILENAME if (VIEWS_DIR / UID_VIEW_FILENAME).is_file() else (GUIDE_DIR / UID_VIEW_FILENAME)
BEPINEX_CFG_REL = Path("BepInEx") / "config" / "de.electrohugin.fmviewexporter.cfg"
BEPINEX_PLUGIN_REL = Path("BepInEx") / "plugins" / "FMViewExporter" / "FMViewExporter.dll"
BEPINEX_PLUGIN_FLAT_REL = Path("BepInEx") / "plugins" / "FMViewExporter.dll"
FM_VIEW_EXPORTER_REPO = "ElectroHugin/FM-View-Exporter"
FM_VIEW_EXPORTER_RELEASES_API = f"https://api.github.com/repos/{FM_VIEW_EXPORTER_REPO}/releases/latest"
FM_VIEW_EXPORTER_RELEASES_URL = f"https://github.com/{FM_VIEW_EXPORTER_REPO}/releases"
FACE_EXTS = (".png", ".webp", ".jpg", ".jpeg")
FACE_MIME = {
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_FACE_CFG_RE = re.compile(
    r'from="([^"]+)"[^>]*?to="graphics/pictures/person/(?:r-)?([0-9]+)/portrait"',
    re.IGNORECASE,
)


class FacepackResolver:
    """Zero-overhead, zero-leak lazy facepack matcher.

    Tier 1: O(1) direct filename probes (<uid>.png, r-<uid>.png, etc.) with 0 bytes RAM.
    Tier 2: Lazy config.xml relative-path index parsed ONLY on demand if Tier 1 misses.
    Never caches image bytes in Python memory; cleared immediately when facepack_dir changes.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._dir_key: str = ""
        self._xml_index: dict[int, str] | None = None
        self._xml_built: bool = False
        self._xml_building: bool = False
        self._xml_done_ev: threading.Event | None = None
        self._gen: int = 0
        self._ready_cbs: list[Any] = []

    def clear_ready_callbacks(self) -> None:
        with self._lock:
            self._ready_cbs.clear()

    def clear(self) -> None:
        with self._lock:
            self._gen += 1
            self._dir_key = ""
            self._xml_index = None
            self._xml_built = False
            self._xml_building = False
            ev = self._xml_done_ev
            self._xml_done_ev = None
            self._ready_cbs.clear()
        if ev is not None:
            ev.set()

    @staticmethod
    def _resolve_from_index(root: Path, idx: dict[int, str] | None, uid: int) -> Path | None:
        if not idx:
            return None
        rel = idx.get(uid)
        if not rel:
            return None
        try:
            root_res = root.resolve()
        except OSError:
            return None
        cand = root / rel
        try:
            cand_res = cand.resolve()
            if root_res != cand_res and root_res not in cand_res.parents:
                return None
        except OSError:
            return None
        if cand.is_file():
            return cand
        for ext in FACE_EXTS:
            with_ext = root / f"{rel}{ext}"
            try:
                we_res = with_ext.resolve()
                if root_res != we_res and root_res not in we_res.parents:
                    continue
            except OSError:
                continue
            if with_ext.is_file():
                return with_ext
        return None

    def _start_xml_build_locked(self, root: Path, key: str) -> threading.Event:
        self._gen += 1
        gen = self._gen
        ev = threading.Event()
        self._xml_building = True
        self._xml_done_ev = ev

        def _worker() -> None:
            idx: dict[int, str] = {}
            try:
                idx = self._build_xml_index(root)
            except Exception:
                idx = {}
            cbs: list[Any] = []
            with self._lock:
                if self._gen == gen and self._dir_key == key:
                    self._xml_index = idx
                    self._xml_built = True
                    self._xml_building = False
                    cbs = list(self._ready_cbs)
                    self._ready_cbs.clear()
            ev.set()
            for cb in cbs:
                try:
                    cb()
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True, name="fm27-facepack-xml").start()
        return ev

    def resolve_nonblocking(
        self,
        raw_dir: str | None,
        uid: int,
        on_ready: Any = None,
    ) -> tuple[Path | None, bool]:
        """Resolve a player face without ever blocking the GUI thread on config.xml parsing.

        Returns (path_or_none, pending_xml_build). When pending_xml_build is True, a single
        daemon thread is building the Tier-2 config.xml index and will invoke on_ready() once done.
        """
        text = str(raw_dir or "").strip()
        if not text or uid <= 0:
            return None, False
        root = resolve_app_path(text)
        if not root.is_dir():
            return None, False
        direct = self._probe_direct(root, uid)
        if direct is not None:
            return direct, False
        key = str(root).lower()
        with self._lock:
            if self._dir_key != key:
                self._gen += 1
                self._dir_key = key
                self._xml_index = None
                self._xml_built = False
                self._xml_building = False
                prev_ev = self._xml_done_ev
                self._xml_done_ev = None
                self._ready_cbs.clear()
                if prev_ev is not None:
                    prev_ev.set()
            if self._xml_built:
                idx = self._xml_index
            else:
                if callable(on_ready) and on_ready not in self._ready_cbs:
                    if len(self._ready_cbs) >= 8:
                        self._ready_cbs.pop(0)
                    self._ready_cbs.append(on_ready)
                if not self._xml_building:
                    self._start_xml_build_locked(root, key)
                return None, True
        return self._resolve_from_index(root, idx, uid), False

    @staticmethod
    def _probe_direct(root: Path, uid: int) -> Path | None:
        for base in (root, root / "faces"):
            if not base.is_dir():
                continue
            for stem in (str(uid), f"r-{uid}"):
                for ext in FACE_EXTS:
                    cand = base / f"{stem}{ext}"
                    if cand.is_file():
                        return cand
        return None

    def _build_xml_index(self, root: Path) -> dict[int, str]:
        """Fast, zero-syscall, low-RAM parser for non-identity config.xml face mappings."""
        mapping: dict[int, str] = {}
        try:
            # Tuple of (xml_path, sub_prefix_posix). Uses os.scandir (0 extra stat() syscalls on 250k-file megapacks).
            xml_targets: list[tuple[Path, str]] = []
            root_xml = root / "config.xml"
            if root_xml.is_file():
                xml_targets.append((root_xml, ""))
            with os.scandir(root) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        sub_dir = Path(entry.path)
                        sub_xml = sub_dir / "config.xml"
                        if sub_xml.is_file():
                            xml_targets.append((sub_xml, entry.name))
                        if entry.name.lower() == "faces":
                            try:
                                with os.scandir(sub_dir) as sub_it:
                                    for sub_entry in sub_it:
                                        if sub_entry.is_dir(follow_symlinks=False):
                                            deep_xml = Path(sub_entry.path) / "config.xml"
                                            if deep_xml.is_file():
                                                xml_targets.append((deep_xml, f"{entry.name}/{sub_entry.name}"))
                            except OSError:
                                pass

            for xml_path, prefix in xml_targets:
                try:
                    txt = xml_path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for rel_from, uid_str in _FACE_CFG_RE.findall(txt):
                    rel_clean = rel_from.replace("\\", "/").lstrip("/")
                    # Skip identity root mappings (<uid> / r-<uid>) — _probe_direct already resolves them in O(1) with 0 RAM!
                    if not prefix and (rel_clean == uid_str or rel_clean == f"r-{uid_str}"):
                        continue
                    parts = rel_clean.split("/")
                    if ".." in parts or (parts and ":" in parts[0]):
                        continue
                    uid_int = int(uid_str)
                    if uid_int not in mapping:
                        mapping[uid_int] = f"{prefix}/{rel_clean}" if prefix else rel_clean
        except OSError:
            pass
        return mapping

    def resolve(self, raw_dir: str | None, uid: int) -> Path | None:
        text = str(raw_dir or "").strip()
        if not text or uid <= 0:
            return None
        root = resolve_app_path(text)
        if not root.is_dir():
            return None
        direct = self._probe_direct(root, uid)
        if direct is not None:
            return direct
        key = str(root).lower()
        wait_ev: threading.Event | None = None
        with self._lock:
            if self._dir_key != key:
                self._gen += 1
                self._dir_key = key
                self._xml_index = None
                self._xml_built = False
                self._xml_building = False
                prev_ev = self._xml_done_ev
                self._xml_done_ev = None
                self._ready_cbs.clear()
                if prev_ev is not None:
                    prev_ev.set()
            if self._xml_built:
                idx = self._xml_index
            elif self._xml_building and self._xml_done_ev is not None:
                wait_ev = self._xml_done_ev
                idx = None
            else:
                self._xml_index = self._build_xml_index(root)
                self._xml_built = True
                idx = self._xml_index
        if wait_ev is not None:
            wait_ev.wait(timeout=15.0)
            with self._lock:
                idx = self._xml_index if (self._dir_key == key and self._xml_built) else None
        return self._resolve_from_index(root, idx, uid)


def detect_os_key(platform_name: str | None = None) -> str:
    plat = (platform_name or sys.platform).lower()
    if plat.startswith("win"):
        return "windows"
    if plat == "darwin":
        return "macos"
    return "linux"


def os_label(os_key: str) -> str:
    return {"windows": "Windows", "macos": "macOS", "linux": "Linux"}.get(os_key, "Linux")


def clean_path_text(raw: str | Path | None) -> str:
    """Trim whitespace and matching surrounding quotes (e.g. Windows Explorer 'Copy as path')."""
    text = str(raw or "").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1].strip()
    return text


def resolve_app_path(raw: str | Path | None, default_rel: str = "") -> Path:
    text = clean_path_text(raw) or default_rel
    p = Path(text).expanduser()
    if not p.is_absolute():
        p = APP_ROOT / p
    return p.resolve()


def normalize_fm_game_dir(raw: str | Path | None) -> Path | None:
    """Resolve an FM27 game folder path, cleanly mapping pasted fm.exe / GameAssembly.dll paths to their folder."""
    text = clean_path_text(raw)
    if not text:
        return None
    p = resolve_app_path(text)
    if p.is_file() and p.name.lower() in ("fm.exe", "gameassembly.dll", "winhttp.dll"):
        return p.parent
    return p


def resolve_exports_dir(cfg: dict[str, Any]) -> Path:
    raw = str(cfg.get("exports_dir") or "").strip()
    if not raw:
        raw = DEFAULT_EXPORTS_REL
    return resolve_app_path(raw, DEFAULT_EXPORTS_REL)


def is_inside_app(path: Path) -> bool:
    try:
        path.resolve().relative_to(APP_ROOT.resolve())
        return True
    except ValueError:
        return False


def _windows_reg_str(hive_name: str, subkey: str, value_name: str) -> str:
    if not sys.platform.startswith("win"):
        return ""
    try:
        import winreg
        hive = getattr(winreg, hive_name, None)
        if hive is None:
            return ""
        with winreg.OpenKey(hive, subkey) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return os.path.expandvars(str(val or "")).strip()
    except OSError:
        return ""


def _epic_fm27_install_dirs() -> list[Path]:
    out: list[Path] = []
    prog_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    manifest = Path(prog_data) / "Epic" / "UnrealEngineLauncher" / "LauncherInstalled.dat"
    if not manifest.is_file():
        return out
    try:
        data = json.loads(manifest.read_text(encoding="utf-8", errors="ignore"))
        for entry in (data.get("InstallationList") or []):
            if not isinstance(entry, dict):
                continue
            loc = str(entry.get("InstallLocation") or "").strip()
            app_name = str(entry.get("AppName") or "").strip().lower()
            if not loc:
                continue
            low = loc.lower()
            if ("football manager 27" in low or "footballmanager27" in low or "footballmanager27" in app_name or "fm27" in app_name):
                out.append(Path(loc))
    except Exception:
        pass
    return out


def _steam_library_roots(os_key: str) -> list[Path]:
    home = Path.home()
    roots: list[Path] = []
    if os_key == "windows":
        candidates: list[Path] = []
        for hive_name, subkey, val_name in (
            ("HKEY_CURRENT_USER", r"Software\Valve\Steam", "SteamPath"),
            ("HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            ("HKEY_LOCAL_MACHINE", r"SOFTWARE\Valve\Steam", "InstallPath"),
        ):
            reg_steam = _windows_reg_str(hive_name, subkey, val_name)
            if reg_steam:
                candidates.append(Path(reg_steam))
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        candidates.extend([Path(pf86) / "Steam", Path(pf) / "Steam"])
    elif os_key == "macos":
        candidates = [home / "Library" / "Application Support" / "Steam"]
    else:
        candidates = [
            home / ".local" / "share" / "Steam",
            home / ".steam" / "steam",
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
            home / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
        ]

    seen: set[str] = set()
    for base in candidates:
        if not base.is_dir():
            continue
        key = str(base.resolve()).lower()
        if key not in seen:
            seen.add(key)
            roots.append(base)
        vdf = base / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            try:
                txt = vdf.read_text(encoding="utf-8", errors="ignore")
                for match in re.findall(r'"path"\s*"([^"]+)"', txt):
                    lib = Path(match.replace("\\\\", "\\"))
                    if lib.is_dir():
                        lkey = str(lib.resolve()).lower()
                        if lkey not in seen:
                            seen.add(lkey)
                            roots.append(lib)
            except OSError:
                pass
    return roots


def candidate_games_dirs(os_key: str | None = None) -> list[Path]:
    key = os_key or detect_os_key()
    home = Path.home()
    candidates: list[Path] = []
    if key == "windows":
        reg_docs = _windows_reg_str(
            "HKEY_CURRENT_USER",
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            "Personal",
        )
        if reg_docs:
            candidates.append(Path(reg_docs) / "Sports Interactive" / "Football Manager 27" / "games")
        candidates.append(home / "Documents" / "Sports Interactive" / "Football Manager 27" / "games")
        onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
        if onedrive:
            candidates.append(Path(onedrive) / "Documents" / "Sports Interactive" / "Football Manager 27" / "games")
        candidates.append(home / "OneDrive" / "Documents" / "Sports Interactive" / "Football Manager 27" / "games")
    elif key == "macos":
        candidates.append(home / "Library" / "Application Support" / "Sports Interactive" / "Football Manager 27" / "games")
        candidates.append(home / "Documents" / "Sports Interactive" / "Football Manager 27" / "games")
    else:
        for steam_root in _steam_library_roots("linux"):
            compat = steam_root / "steamapps" / "compatdata"
            if compat.is_dir():
                try:
                    for pfx in compat.glob("*/pfx/drive_c/users/steamuser/Documents/Sports Interactive/Football Manager 27/games"):
                        candidates.append(pfx)
                except OSError:
                    pass
        candidates.append(home / "Documents" / "Sports Interactive" / "Football Manager 27" / "games")

    unique: list[Path] = []
    seen: set[str] = set()
    for p in candidates:
        norm = str(p).lower()
        if norm not in seen:
            seen.add(norm)
            unique.append(p)
    return unique


def default_games_dir(os_key: str | None = None) -> Path:
    candidates = candidate_games_dirs(os_key)
    for p in candidates:
        if p.is_dir() and any(p.glob("*.fm")):
            return p
    for p in candidates:
        if p.is_dir():
            return p
    return candidates[0]


def resolve_games_dir(cfg: dict[str, Any], os_key: str | None = None) -> Path:
    raw = str(cfg.get("games_dir") or "").strip()
    if raw:
        return resolve_app_path(raw)
    return default_games_dir(os_key)


def detect_fm_game_dir(os_key: str | None = None) -> Path | None:
    key = os_key or detect_os_key()
    candidates: list[Path] = []
    for lib in _steam_library_roots(key):
        candidates.append(lib / "steamapps" / "common" / "Football Manager 27")
    if key == "windows":
        candidates.extend(_epic_fm27_install_dirs())
        candidates.extend([
            Path(r"C:\Program Files\Epic Games\FootballManager27"),
            Path(r"C:\Program Files\Epic Games\Football Manager 27"),
            Path(r"C:\XboxGames\Football Manager 27\Content"),
        ])
    elif key == "macos":
        candidates.append(Path("/Applications/Football Manager 27.app"))
    for p in candidates:
        if p.is_dir() and (_fm_dir_looks_valid(p) or (key == "macos" and p.suffix.lower() == ".app")):
            return p
    for p in candidates:
        if p.is_dir():
            return p
    return None


def format_bepinex_output_folder(exports_dir: Path, os_key: str | None = None) -> str:
    """Format OutputFolder for de.electrohugin.fmviewexporter.cfg (handles Linux Proton & macOS CrossOver/Whisky Z:\\ mapping)."""
    key = os_key or detect_os_key()
    resolved = exports_dir.resolve()
    if key in ("linux", "macos"):
        posix = resolved.as_posix()
        if posix.startswith("/"):
            return "Z:" + posix.replace("/", "\\")
    return str(resolved)


def render_bepinex_cfg(output_folder: str, hotkey: str = "F8") -> str:
    clean_hotkey = (hotkey or "F8").strip() or "F8"
    return (
        "## Settings file for FM View Exporter (configured by FMPY27)\n"
        "## Plugin GUID: de.electrohugin.fmviewexporter\n\n"
        "[Export]\n\n"
        "## English = comma separator, German = semicolon.\n"
        "CsvStyle = English\n\n"
        "## Target folder inside FMPY27 (self-contained CSV exports subfolder).\n"
        f"OutputFolder = {output_folder}\n\n"
        "## Optional filename prefix (empty = default).\n"
        "FilePrefix = \n\n"
        "## true = timestamped filenames so multiple slices never overwrite each other.\n"
        "Timestamp = true\n\n"
        "## CsvOnly avoids redundant HTML duplicates (bloat-free).\n"
        "Formats = CsvOnly\n\n"
        "## false = no sideways scroll needed with a 1-column Unique ID view.\n"
        "ScanColumns = false\n\n"
        "## Minimum frames waited after each scroll step (bump to 2 if rows are ever missed).\n"
        "FramesPerStep = 1\n\n"
        "## Rows rendered per scroll step (400 is fast; lower to 200 on slower PCs).\n"
        "RowsPerStep = 400\n\n"
        "[Hotkeys]\n\n"
        "## Key to export the visible FM27 player table (e.g. F8, F9, Ctrl+Shift+E).\n"
        f"Export = {clean_hotkey}\n\n"
        "## UI diagnostic dump key.\n"
        "Diagnose = F10\n"
    )


def _read_cfg_key(cfg_text: str, section: str, key: str) -> str | None:
    cur_section = ""
    for line in cfg_text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            cur_section = s[1:-1].strip().lower()
            continue
        if cur_section == section.lower() and "=" in s:
            k, v = s.split("=", 1)
            if k.strip().lower() == key.lower():
                return v.strip()
    return None


def write_bepinex_cfg(fm_game_dir: Path, exports_dir: Path, hotkey: str = "F8", os_key: str | None = None) -> Path:
    if fm_game_dir and fm_game_dir.is_file() and fm_game_dir.name.lower() in ("fm.exe", "gameassembly.dll", "winhttp.dll"):
        fm_game_dir = fm_game_dir.parent
    if not fm_game_dir.is_dir():
        raise FileNotFoundError(f"FM27 game folder not found: {fm_game_dir}")
    if fm_game_dir.suffix.lower() == ".app":
        raise ValueError(
            "FM View Exporter (BepInEx plugin) uses Windows APIs (user32.dll) and cannot run inside native macOS Football Manager 27 (.app).\n\n"
            "Select a Windows FM27 folder containing fm.exe (e.g. via CrossOver / Whisky / Parallels) to write a BepInEx config."
        )
    if not (_fm_dir_looks_valid(fm_game_dir) or (fm_game_dir / "BepInEx").is_dir()):
        raise ValueError(
            f"Selected folder does not look like a Football Manager 27 install folder:\n{fm_game_dir}\n\n"
            "Expected fm.exe, GameAssembly.dll, fm_Data, or an existing BepInEx folder inside this directory.\n"
            "(Make sure you selected the game install folder, NOT Documents\\Sports Interactive\\Football Manager 27\\games.)"
        )
    exports_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = fm_game_dir / BEPINEX_CFG_REL
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
    except PermissionError as exc:
        raise PermissionError(
            f"No write permission in:\n{fm_game_dir}\n\n"
            "Close Football Manager 27 if it is running, or run FMPY27 as Administrator to write the BepInEx config."
        ) from exc
    out_folder = format_bepinex_output_folder(exports_dir, os_key)
    clean_hotkey = (hotkey or "F8").strip() or "F8"

    def _save_cfg(content: str) -> None:
        try:
            cfg_path.write_text(content, encoding="utf-8")
        except PermissionError as exc:
            raise PermissionError(
                f"Cannot write BepInEx config:\n{cfg_path}\n\n"
                "Close Football Manager 27 if it is running, or run FMPY27 as Administrator."
            ) from exc

    if cfg_path.is_file():
        # Preserve existing comments/extra keys while updating or inserting the essential export settings cleanly.
        updates = {
            ("export", "csvstyle"): ("Export", "CsvStyle", "English"),
            ("export", "outputfolder"): ("Export", "OutputFolder", out_folder),
            ("export", "timestamp"): ("Export", "Timestamp", "true"),
            ("export", "formats"): ("Export", "Formats", "CsvOnly"),
            ("export", "scancolumns"): ("Export", "ScanColumns", "false"),
            ("export", "framesperstep"): ("Export", "FramesPerStep", "1"),
            ("export", "rowsperstep"): ("Export", "RowsPerStep", "400"),
            ("hotkeys", "export"): ("Hotkeys", "Export", clean_hotkey),
        }
        lines = cfg_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        seen: set[tuple[str, str]] = set()
        seen_sections: set[str] = set()
        cur_sec = ""
        new_lines: list[str] = []

        def _flush_missing_for_section(sec_low: str) -> None:
            if not sec_low:
                return
            missing_items = [
                (canon_key, val)
                for (s_low, k_low), (_s_name, canon_key, val) in updates.items()
                if s_low == sec_low and (s_low, k_low) not in seen
            ]
            if not missing_items:
                return
            trailing_blanks: list[str] = []
            while new_lines and not new_lines[-1].strip():
                trailing_blanks.append(new_lines.pop())
            for canon_key, val in missing_items:
                new_lines.append(f"{canon_key} = {val}")
                seen.add((sec_low, canon_key.lower()))
            new_lines.extend(reversed(trailing_blanks))

        for line in lines:
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                _flush_missing_for_section(cur_sec)
                cur_sec = s[1:-1].strip().lower()
                seen_sections.add(cur_sec)
                new_lines.append(line)
                continue
            if not s.startswith("#") and not s.startswith(";") and "=" in s:
                k = s.split("=", 1)[0].strip()
                pair = (cur_sec, k.lower())
                if pair in updates:
                    new_lines.append(f"{k} = {updates[pair][2]}")
                    seen.add(pair)
                    continue
            new_lines.append(line)
        _flush_missing_for_section(cur_sec)

        for sec_low, sec_title in (("export", "Export"), ("hotkeys", "Hotkeys")):
            if sec_low in seen_sections:
                continue
            rem = [
                (canon_key, val)
                for (s_low, k_low), (_s_name, canon_key, val) in updates.items()
                if s_low == sec_low and (s_low, k_low) not in seen
            ]
            if rem:
                if new_lines and new_lines[-1].strip():
                    new_lines.append("")
                new_lines.append(f"[{sec_title}]")
                for canon_key, val in rem:
                    new_lines.append(f"{canon_key} = {val}")
                    seen.add((sec_low, canon_key.lower()))

        _save_cfg("\n".join(new_lines) + "\n")
    else:
        _save_cfg(render_bepinex_cfg(out_folder, clean_hotkey))
    return cfg_path


def list_guide_slides(slides_dir: Path | None = None) -> list[dict[str, Any]]:
    folder = slides_dir or SLIDES_DIR
    slides: list[dict[str, Any]] = []
    if not folder.is_dir():
        return slides
    for idx in range(1, 7):
        p = folder / f"{idx}.png"
        if p.is_file():
            slides.append({"index": idx, "filename": p.name, "url": f"/api/guide_slide/{idx}"})
    return slides


def resolve_views_dir(cfg: dict[str, Any], os_key: str | None = None) -> Path:
    games_dir = resolve_games_dir(cfg, os_key)
    if games_dir.name.lower() == "games":
        return games_dir.parent / "views"
    return games_dir / "views"


def install_uid_view(cfg: dict[str, Any], os_key: str | None = None) -> Path:
    if not UID_VIEW_SRC.is_file():
        raise FileNotFoundError(f"Bundled FM27 view file missing: {UID_VIEW_SRC}")
    views_dir = resolve_views_dir(cfg, os_key)
    views_dir.mkdir(parents=True, exist_ok=True)
    dst = views_dir / UID_VIEW_FILENAME
    shutil.copy2(UID_VIEW_SRC, dst)
    return dst


def has_bepinex_core(fm_dir: Path) -> bool:
    if not (fm_dir / "BepInEx" / "core").is_dir():
        return False
    if (fm_dir / "winhttp.dll").is_file():
        return (fm_dir / "doorstop_config.ini").is_file() and (fm_dir / "dotnet").is_dir()
    return (fm_dir / "libdoorstop.dylib").is_file() or (fm_dir / "run_bepinex.sh").is_file()


def has_fmviewexporter_plugin(fm_dir: Path) -> bool:
    return (fm_dir / BEPINEX_PLUGIN_REL).is_file() or (fm_dir / BEPINEX_PLUGIN_FLAT_REL).is_file()


_fm_dir_has_bepinex_core = has_bepinex_core


def _fm_dir_looks_valid(fm_dir: Path) -> bool:
    return (
        (fm_dir / "fm.exe").is_file()
        or (fm_dir / "GameAssembly.dll").is_file()
        or (fm_dir / "fm_Data").is_dir()
    )


def _parse_sha256sums(text: str) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in str(text or "").splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(?:\./)?(.+?)\s*$", line)
        if m:
            sums[Path(m.group(2)).name.lower()] = m.group(1).lower()
    return sums


def _fetch_fm_view_exporter_release(timeout: float = 15.0) -> dict[str, Any]:
    """Fetch latest FM View Exporter release metadata (with redirect fallback if GitHub API rate-limits)."""
    req = urllib.request.Request(
        FM_VIEW_EXPORTER_RELEASES_API,
        headers={"User-Agent": "FMPY27-Setup", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        tag = str(data.get("tag_name") or "").strip()
        assets = [a for a in (data.get("assets") or []) if isinstance(a, dict)]
        full_asset = next(
            (a for a in assets if str(a.get("name") or "").lower().endswith(".zip") and "komplett" in str(a.get("name") or "").lower()),
            None,
        )
        plugin_asset = next(
            (a for a in assets if str(a.get("name") or "").lower().endswith(".zip") and "plugin" in str(a.get("name") or "").lower()),
            None,
        )
        if full_asset is None:
            zips = [a for a in assets if str(a.get("name") or "").lower().endswith(".zip") and a is not plugin_asset]
            zips.sort(key=lambda a: int(a.get("size") or 0), reverse=True)
            full_asset = zips[0] if zips else None
        sha_asset = next(
            (a for a in assets if str(a.get("name") or "").lower() == "sha256sums.txt"),
            None,
        )
        if not tag or (full_asset is None and plugin_asset is None):
            raise RuntimeError("FM View Exporter release did not contain an installable .zip bundle.")
        return {
            "tag": tag,
            "full_asset": full_asset,
            "plugin_asset": plugin_asset,
            "sha256_asset": sha_asset,
            "html_url": str(data.get("html_url") or FM_VIEW_EXPORTER_RELEASES_URL),
        }
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 429):
            raise RuntimeError(f"Could not query GitHub releases (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"No internet connection or GitHub is unreachable: {exc.reason}") from exc

    # Fallback when GitHub REST API hits unauthenticated rate limit: resolve /releases/latest redirect.
    try:
        fb_req = urllib.request.Request(
            f"{FM_VIEW_EXPORTER_RELEASES_URL}/latest",
            headers={"User-Agent": "FMPY27-Setup"},
        )
        with urllib.request.urlopen(fb_req, timeout=timeout) as resp:
            final_url = str(resp.geturl() or "")
        tag = final_url.rstrip("/").rsplit("/", 1)[-1].strip()
        if not tag or tag.lower() in ("latest", "releases"):
            raise RuntimeError("Could not determine latest FM View Exporter release tag.")
        base = f"{FM_VIEW_EXPORTER_RELEASES_URL}/download/{tag}"
        full_name = f"FMViewExporter-{tag}-komplettpaket.zip"
        plug_name = f"FMViewExporter-{tag}-plugin.zip"
        return {
            "tag": tag,
            "full_asset": {"name": full_name, "size": 0, "browser_download_url": f"{base}/{full_name}"},
            "plugin_asset": {"name": plug_name, "size": 0, "browser_download_url": f"{base}/{plug_name}"},
            "sha256_asset": {"name": "SHA256SUMS.txt", "size": 0, "browser_download_url": f"{base}/SHA256SUMS.txt"},
            "html_url": final_url or FM_VIEW_EXPORTER_RELEASES_URL,
        }
    except Exception as exc:
        raise RuntimeError(f"Could not fetch latest FM View Exporter release from GitHub: {exc}") from exc


def _download_bytes_with_progress(
    url: str,
    *,
    expected_size: int = 0,
    timeout: float = 45.0,
    on_progress: Callable[[str, int], None] | None = None,
    stage_label: str = "Downloading",
    pct_start: int = 8,
    pct_end: int = 72,
) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "FMPY27-Setup"})
    buf = bytearray()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            hdr_len = resp.headers.get("Content-Length")
            total = int(hdr_len) if (hdr_len and hdr_len.isdigit()) else int(expected_size or 0)
            last_pct = -1
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if on_progress is not None:
                    if total > 0:
                        frac = min(1.0, len(buf) / float(total))
                        pct = pct_start + int(round(frac * (pct_end - pct_start)))
                        if pct != last_pct:
                            last_pct = pct
                            mb_done = len(buf) / (1024.0 * 1024.0)
                            mb_tot = total / (1024.0 * 1024.0)
                            on_progress(f"{stage_label}… {mb_done:.1f} / {mb_tot:.1f} MB ({int(round(frac * 100))}%)", pct)
                    else:
                        mb_done = len(buf) / (1024.0 * 1024.0)
                        on_progress(f"{stage_label}… {mb_done:.1f} MB", pct_start)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Download failed ({stage_label}): {exc.reason}") from exc
    except (TimeoutError, OSError, Exception) as exc:
        raise RuntimeError(f"Download interrupted ({stage_label}): {exc}") from exc
    return bytes(buf)


def _safe_extract_zip_bytes(
    zip_bytes: bytes,
    dest_dir: Path,
    *,
    skip_rel_paths: set[str] | None = None,
    on_progress: Callable[[str, int], None] | None = None,
) -> int:
    dest_root = dest_dir.resolve()
    skip_norm = {p.replace("\\", "/").strip("/").lower() for p in (skip_rel_paths or set())}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        infos = zf.infolist()
        # Validate every archive entry BEFORE writing a single file.
        validated: list[tuple[zipfile.ZipInfo, Path]] = []
        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if not raw_name or raw_name.startswith("/"):
                raise RuntimeError(f"Unsafe archive entry (absolute path): {info.filename}")
            parts = [p for p in raw_name.split("/") if p]
            if any(p in (".", "..") or ":" in p for p in parts):
                raise RuntimeError(f"Unsafe archive entry (path traversal): {info.filename}")
            # Reject Unix symlinks.
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise RuntimeError(f"Unsafe archive entry (symlink): {info.filename}")
            rel_key = "/".join(parts).lower()
            if rel_key in skip_norm:
                continue
            target = (dest_root / Path(*parts)).resolve()
            if target != dest_root and dest_root not in target.parents:
                raise RuntimeError(f"Unsafe archive entry escapes FM27 folder: {info.filename}")
            validated.append((info, target))

        total_files = sum(1 for info, _ in validated if not info.is_dir())
        extracted = 0
        for info, target in validated:
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            data = zf.read(info)
            try:
                target.write_bytes(data)
            except PermissionError as exc:
                raise PermissionError(
                    f"Could not write '{target.name}' in your FM27 folder.\n\n"
                    "Make sure Football Manager 27 is completely closed, then try Auto-Setup again "
                    "(or run FMPY27 as Administrator if FM27 is installed in a protected folder)."
                ) from exc
            extracted += 1
            if on_progress is not None and total_files > 0 and (extracted == total_files or extracted % 15 == 0):
                pct = 78 + int(round((extracted / float(total_files)) * 14))
                on_progress(f"Extracting BepInEx & FMViewExporter ({extracted}/{total_files} files)…", pct)
        return extracted


def auto_install_bepinex(
    fm_game_dir: Path,
    exports_dir: Path,
    *,
    cfg: dict[str, Any] | None = None,
    hotkey: str = "F8",
    os_key: str | None = None,
    force_full: bool = False,
    install_view: bool = True,
    on_progress: Callable[[str, int], None] | None = None,
) -> dict[str, Any]:
    """Download, SHA-256 verify, extract, and configure BepInEx 6 + FMViewExporter into FM27 with zero temp leftovers."""
    key = os_key or detect_os_key()

    def _emit(msg: str, pct: int) -> None:
        if on_progress is not None:
            on_progress(msg, pct)

    if fm_game_dir and fm_game_dir.is_file() and fm_game_dir.name.lower() in ("fm.exe", "gameassembly.dll", "winhttp.dll"):
        fm_game_dir = fm_game_dir.parent

    if not fm_game_dir or not fm_game_dir.is_dir():
        raise FileNotFoundError(
            f"FM27 install folder not found: {fm_game_dir}\n\n"
            "Click Browse… and select the folder containing fm.exe (e.g. Steam\\steamapps\\common\\Football Manager 27)."
        )

    if fm_game_dir.suffix.lower() == ".app" or (key == "macos" and not (fm_game_dir / "fm.exe").is_file()):
        raise RuntimeError(
            "FM View Exporter (BepInEx plugin) uses Windows APIs (user32.dll) and cannot run inside native macOS Football Manager 27 (.app).\n\n"
            "• Full .fm save scouting works 100% natively on macOS without BepInEx.\n"
            "• If you run Windows FM27 on macOS via CrossOver, Whisky, or Parallels, select the folder containing fm.exe and click Auto-Setup again."
        )

    if not _fm_dir_looks_valid(fm_game_dir):
        raise ValueError(
            f"Selected folder does not look like a Football Manager 27 install folder:\n{fm_game_dir}\n\n"
            "Expected fm.exe or GameAssembly.dll inside this folder.\n"
            "(Make sure you selected the game install folder, NOT Documents\\Sports Interactive\\Football Manager 27\\games.)"
        )

    _emit("Checking FM27 folder permissions…", 2)
    probe = fm_game_dir / ".fmpy27_write_probe"
    try:
        probe.write_bytes(b"ok")
    except PermissionError as exc:
        raise PermissionError(
            f"No write permission in:\n{fm_game_dir}\n\n"
            "Close Football Manager 27 if it is running, or run FMPY27 as Administrator to install BepInEx into this folder."
        ) from exc
    finally:
        try:
            if probe.exists():
                probe.unlink()
        except OSError:
            pass

    _emit("Checking latest FM View Exporter release on GitHub…", 5)
    rel = _fetch_fm_view_exporter_release()
    has_core = has_bepinex_core(fm_game_dir)
    use_plugin_only = bool(has_core and not force_full and rel.get("plugin_asset") is not None)

    # Detect locked DLLs early (FM27 currently running) before downloading.
    lock_targets = (
        (fm_game_dir / BEPINEX_PLUGIN_REL, fm_game_dir / BEPINEX_PLUGIN_FLAT_REL)
        if use_plugin_only
        else (fm_game_dir / "winhttp.dll", fm_game_dir / BEPINEX_PLUGIN_REL, fm_game_dir / BEPINEX_PLUGIN_FLAT_REL)
    )
    for locked_cand in lock_targets:
        if locked_cand.is_file():
            try:
                with locked_cand.open("r+b"):
                    pass
            except PermissionError as exc:
                raise PermissionError(
                    f"'{locked_cand.name}' is currently locked by another process.\n\n"
                    "Please close Football Manager 27 completely, then click Auto-Setup again."
                ) from exc

    asset = rel["plugin_asset"] if use_plugin_only else (rel["full_asset"] or rel["plugin_asset"])
    if not asset or not asset.get("browser_download_url"):
        raise RuntimeError("No downloadable FM View Exporter zip archive was found in the latest GitHub release.")

    asset_name = str(asset.get("name") or "FMViewExporter.zip")
    asset_url = str(asset["browser_download_url"])
    asset_size = int(asset.get("size") or 0)

    zip_bytes = _download_bytes_with_progress(
        asset_url,
        expected_size=asset_size,
        on_progress=_emit,
        stage_label=f"Downloading {asset_name}",
        pct_start=8,
        pct_end=72,
    )

    sha_verified = False
    sha_asset = rel.get("sha256_asset")
    if sha_asset and sha_asset.get("browser_download_url"):
        _emit("Verifying SHA-256 checksum…", 75)
        expected_sha: str | None = None
        try:
            sha_raw = _download_bytes_with_progress(
                str(sha_asset["browser_download_url"]),
                timeout=15.0,
                on_progress=None,
                stage_label="SHA256SUMS.txt",
            )
            sums = _parse_sha256sums(sha_raw.decode("utf-8", errors="replace"))
            expected_sha = sums.get(asset_name.lower())
        except Exception:
            expected_sha = None
        if expected_sha:
            actual_sha = hashlib.sha256(zip_bytes).hexdigest().lower()
            if actual_sha != expected_sha:
                raise RuntimeError(
                    f"SHA-256 verification failed for {asset_name}.\n"
                    f"Expected: {expected_sha}\nActual:   {actual_sha}\n\n"
                    "Aborted cleanly without modifying your FM27 folder."
                )
            sha_verified = True

    _emit("Extracting BepInEx & FMViewExporter into FM27…", 78)
    skip_existing = set()
    if (fm_game_dir / BEPINEX_CFG_REL).is_file():
        skip_existing.add(BEPINEX_CFG_REL.as_posix())
    files_extracted = _safe_extract_zip_bytes(
        zip_bytes,
        fm_game_dir,
        skip_rel_paths=skip_existing,
        on_progress=_emit,
    )

    # Remove any stray manual flat copy at BepInEx/plugins/FMViewExporter.dll so BepInEx never loads duplicate GUIDs.
    flat_plugin = fm_game_dir / BEPINEX_PLUGIN_FLAT_REL
    if (fm_game_dir / BEPINEX_PLUGIN_REL).is_file() and flat_plugin.is_file():
        try:
            flat_plugin.unlink()
        except OSError:
            pass

    _emit("Writing BepInEx Exporter config (pointing to logic/exports)…", 94)
    cfg_path = write_bepinex_cfg(fm_game_dir, exports_dir, hotkey=hotkey, os_key=key)

    view_installed = False
    view_path_str = ""
    if install_view and cfg is not None and UID_VIEW_SRC.is_file():
        _emit("Installing 1-Column Unique ID View into FM27 views folder…", 97)
        try:
            gdir = resolve_games_dir(cfg, key)
            if gdir.is_dir() or gdir.parent.is_dir():
                vpath = install_uid_view(cfg, key)
                view_installed = True
                view_path_str = str(vpath)
        except OSError:
            view_installed = False

    _emit("BepInEx & FMViewExporter installed cleanly!", 100)
    return {
        "ok": True,
        "version": str(rel.get("tag") or ""),
        "package_name": asset_name,
        "mode": "plugin_only" if use_plugin_only else "full_bundle",
        "sha256_verified": sha_verified,
        "files_extracted": files_extracted,
        "fm_game_dir": str(fm_game_dir),
        "cfg_path": str(cfg_path),
        "view_installed": view_installed,
        "view_path": view_path_str,
        "needs_proton_override": key == "linux",
    }


def probe_setup_status(
    cfg: dict[str, Any],
    os_key: str | None = None,
    *,
    prefer_cfg_hotkey: bool = False,
) -> dict[str, Any]:
    key = os_key or detect_os_key()
    detected_games = default_games_dir(key)
    games_raw = str(cfg.get("games_dir") or "").strip()
    games_resolved = resolve_games_dir(cfg, key)
    save_count = 0
    if games_resolved.is_dir():
        try:
            save_count = sum(1 for _ in games_resolved.glob("*.fm"))
        except OSError:
            save_count = 0

    exports_raw = str(cfg.get("exports_dir") or "").strip() or DEFAULT_EXPORTS_REL
    exports_resolved = resolve_exports_dir(cfg)
    export_count = 0
    if exports_resolved.is_dir():
        try:
            export_count = sum(
                1 for f in exports_resolved.iterdir()
                if f.is_file() and f.suffix.lower() in (".csv", ".html", ".htm")
            )
        except OSError:
            export_count = 0

    detected_game = detect_fm_game_dir(key)
    fm_raw = clean_path_text(cfg.get("fm_game_dir"))
    fm_resolved = normalize_fm_game_dir(fm_raw) if fm_raw else detected_game
    fm_exists = bool(fm_resolved and fm_resolved.is_dir())
    has_fm_exe = bool(fm_exists and fm_resolved and _fm_dir_looks_valid(fm_resolved))
    has_bepinex_core = bool(fm_exists and fm_resolved and _fm_dir_has_bepinex_core(fm_resolved))
    has_plugin = bool(fm_exists and fm_resolved and has_fmviewexporter_plugin(fm_resolved))
    has_bepinex = bool(has_bepinex_core or has_plugin)
    cfg_path = (fm_resolved / BEPINEX_CFG_REL) if fm_resolved else None
    cfg_exists = bool(cfg_path and cfg_path.is_file())
    expected_out = format_bepinex_output_folder(exports_resolved, key)
    cfg_output = ""
    cfg_hotkey = str(cfg.get("bepinex_hotkey") or "F8").strip() or "F8"
    cfg_matches = False
    cfg_fast_tweaks = False
    if cfg_exists and cfg_path is not None:
        try:
            txt = cfg_path.read_text(encoding="utf-8", errors="ignore")
            cfg_output = _read_cfg_key(txt, "Export", "OutputFolder") or ""
            found_hk = _read_cfg_key(txt, "Hotkeys", "Export")
            if found_hk and not prefer_cfg_hotkey:
                cfg_hotkey = found_hk
            norm_a = cfg_output.strip().replace("/", "\\").rstrip("\\").lower()
            norm_b = expected_out.strip().replace("/", "\\").rstrip("\\").lower()
            cfg_matches = bool(norm_a and norm_a == norm_b)
            fmt_v = str(_read_cfg_key(txt, "Export", "Formats") or "").strip().lower()
            scan_v = str(_read_cfg_key(txt, "Export", "ScanColumns") or "").strip().lower()
            ts_v = str(_read_cfg_key(txt, "Export", "Timestamp") or "").strip().lower()
            style_v = str(_read_cfg_key(txt, "Export", "CsvStyle") or "").strip().lower()
            try:
                fps_v = int(str(_read_cfg_key(txt, "Export", "FramesPerStep") or "0").strip())
            except ValueError:
                fps_v = 0
            try:
                rps_v = int(str(_read_cfg_key(txt, "Export", "RowsPerStep") or "0").strip())
            except ValueError:
                rps_v = 0
            cfg_fast_tweaks = bool(
                fmt_v == "csvonly"
                and scan_v == "false"
                and ts_v == "true"
                and style_v == "english"
                and fps_v == 1
                and rps_v >= 400
            )
        except OSError:
            pass

    views_dir = resolve_views_dir(cfg, key)
    installed_view = views_dir / UID_VIEW_FILENAME
    slides = list_guide_slides(SLIDES_DIR)
    face_raw = str(cfg.get("facepack_dir") or "").strip()
    face_resolved = resolve_app_path(face_raw) if face_raw else None
    face_exists = bool(face_resolved and face_resolved.is_dir())

    return {
        "initialized": bool(cfg.get("initialized", False)),
        "os_key": key,
        "os_label": os_label(key),
        "app_root": str(APP_ROOT.resolve()),
        "games_dir": {
            "raw": games_raw,
            "resolved": str(games_resolved),
            "detected_default": str(detected_games),
            "exists": games_resolved.is_dir(),
            "save_count": save_count,
        },
        "exports_dir": {
            "raw": exports_raw,
            "resolved": str(exports_resolved),
            "default_rel": DEFAULT_EXPORTS_REL,
            "default_resolved": str((APP_ROOT / DEFAULT_EXPORTS_REL).resolve()),
            "bepinex_output_folder": expected_out,
            "is_self_contained": is_inside_app(exports_resolved),
            "exists": exports_resolved.is_dir(),
            "export_count": export_count,
        },
        "facepack": {
            "raw": face_raw,
            "resolved": str(face_resolved) if face_resolved else "",
            "enabled": bool(face_raw),
            "exists": face_exists,
        },
        "bepinex": {
            "fm_game_dir_raw": fm_raw,
            "fm_game_dir": str(fm_resolved) if fm_resolved else "",
            "detected_fm_game_dir": str(detected_game) if detected_game else "",
            "fm_exists": fm_exists,
            "has_fm_exe": has_fm_exe,
            "is_native_macos_app": bool(
                key == "macos" and (not has_fm_exe or (fm_resolved is not None and fm_resolved.suffix.lower() == ".app"))
            ),
            "has_bepinex": has_bepinex,
            "has_bepinex_core": has_bepinex_core,
            "has_plugin": has_plugin,
            "cfg_fast_tweaks": cfg_fast_tweaks,
            "fully_ready": bool(fm_exists and has_bepinex_core and has_plugin and cfg_matches and cfg_fast_tweaks),
            "cfg_path": str(cfg_path) if cfg_path else "",
            "cfg_exists": cfg_exists,
            "cfg_output": cfg_output,
            "cfg_matches_exports": cfg_matches,
            "hotkey": cfg_hotkey,
            "recommended_cfg": render_bepinex_cfg(expected_out, cfg_hotkey),
        },
        "uid_view": {
            "bundled": UID_VIEW_SRC.is_file(),
            "filename": UID_VIEW_FILENAME,
            "views_dir": str(views_dir),
            "installed": installed_view.is_file(),
            "installed_path": str(installed_view),
            "bundle_dir": str(VIEWS_DIR.resolve()),
        },
        "guide_slides": slides,
    }


def pick_folder(title: str, initial_dir: str = "") -> str:
    """Open a native OS folder selection dialog across Windows, macOS, and Linux."""
    os_key = detect_os_key()
    cleaned_init = clean_path_text(initial_dir)
    init_path = resolve_app_path(cleaned_init) if cleaned_init else Path.home()
    init_str = str(init_path) if init_path.is_dir() else str(Path.home())

    if os_key == "macos":
        script = f'POSIX path of (choose folder with prompt {json.dumps(title)} default location POSIX file {json.dumps(init_str)})'
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip().rstrip("/")
            if res.returncode == 1:
                return ""
        except Exception:
            pass
    elif os_key == "linux":
        if shutil.which("zenity"):
            try:
                res = subprocess.run(
                    ["zenity", "--file-selection", "--directory", f"--title={title}", f"--filename={init_str}/"],
                    capture_output=True,
                    text=True,
                )
                if res.returncode == 0 and res.stdout.strip():
                    return res.stdout.strip()
                if res.returncode == 1:
                    return ""
            except Exception:
                pass
        if shutil.which("kdialog"):
            try:
                res = subprocess.run(
                    ["kdialog", "--getexistingdirectory", init_str, "--title", title],
                    capture_output=True,
                    text=True,
                )
                if res.returncode == 0 and res.stdout.strip():
                    return res.stdout.strip()
                if res.returncode == 1:
                    return ""
            except Exception:
                pass

    py_exe = Path(sys.executable)
    if os.name == "nt" and py_exe.name.lower() == "pythonw.exe":
        sibling_py = py_exe.with_name("python.exe")
        if sibling_py.is_file():
            py_exe = sibling_py
    picker_code = (
        "import sys, tkinter as tk, tkinter.filedialog as fd; "
        "r=tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
        f"chosen = fd.askdirectory(title={title!r}, initialdir={init_str!r}, mustexist=True) or ''; "
        "sys.stdout.buffer.write(chosen.encode('utf-8'))"
    )
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    res = subprocess.run(
        [str(py_exe), "-B", "-c", picker_code],
        capture_output=True,
        env=env,
        creationflags=flags,
    )
    return res.stdout.decode("utf-8", errors="replace").strip()


def open_folder_in_os(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os_key = detect_os_key()
    if os_key == "windows":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif os_key == "macos":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])

