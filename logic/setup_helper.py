# language: Python 3.11+, file: logic/setup_helper.py, target: Cross-platform OS path detection, BepInEx FM View Exporter config, and tutorial video helper
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any, Callable

from vital_assets import vitals_root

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
_BUNDLED_EXPORTER_VERSION = "1.0.2"
_BUNDLED_BEPINEX_BUILD = 755
_BUNDLED_EXPORTER_SHA256 = "047cc72a7c81253baef6a92d241886436f7d1de13d5056550bbd139f1463ba51"
_UPGRADABLE_EXPORTER_SHA256 = frozenset({
    "6817eb9e8c6dd7f2e8d76e010dc2465177cf496818d83c7951cee17ca5cd00e2",  # v1.0.1
    "71d4c39d7640a1e6d335859e9eb4a7d1ad7b55eef7bc96330d6444c6109e82b8",  # v1.0.0
    "2462d2d8757f2363d432e3d9912196eecb731d6be49e8f5a16fbf5d86932982e",  # v0.0.2-test.2
    "99a7f52d44fcb860f1518a9e87680015fa0f9ab8c6ae6d179e5e382c69476488",  # v0.0.2-test.1
    "3a7134fd3d2260da8b89f51e565f62023177536d5b03a3844e4baf63ad0eb822",  # v0.0.1-erkundung.1
    "793b96d03753deede729e534c15585c81d52fe8a6df0377bfa03f133b369f8ef",  # Local 1.0.1.1 column-order build
})
_EXPORTER_UPGRADE_LOCK = threading.Lock()
_BUNDLED_BEPINEX_SHA256 = {
    "win-x64": "3616d6a67f5f595973ec4aa7bd7edaf7f799d5bb9926f7146a6dcc7b4abf478f",
    "linux-x64": "b83bfeaf736f4b4807d08b50f3c62910c8d765b0e37ce7909edefbca1f21615c",
    "macos-x64": "0e9147d0d3ca88607bfc11b771a771ac2c83224d349ede2c12aed8859172349e",
}
_BUNDLED_BEPINEX_URLS = {
    "win-x64": "https://builds.bepinex.dev/projects/bepinex_be/755/BepInEx-Unity.IL2CPP-win-x64-6.0.0-be.755%2B3fab71a.zip",
    "linux-x64": "https://builds.bepinex.dev/projects/bepinex_be/755/BepInEx-Unity.IL2CPP-linux-x64-6.0.0-be.755%2B3fab71a.zip",
    "macos-x64": "https://builds.bepinex.dev/projects/bepinex_be/755/BepInEx-Unity.IL2CPP-macos-x64-6.0.0-be.755%2B3fab71a.zip",
}
_BUNDLED_EXPORTER_URL = "https://raw.githubusercontent.com/yapayzekaitem-debug/fmpy27/18aca40/logic/data/vitals-bootstrap/fmviewexporter/FMViewExporter.dll"
_BUNDLED_UNITY_LIBS_URL = "https://unity.bepinex.dev/libraries/6000.3.18.zip"
_BUNDLED_UNITY_LIBS_SHA256 = "e84bedd41486a682cf3482e7dd029eca950f733b0f193c7d4581eab875adcc9e"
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
                    # Skip identity root mappings (<uid> / r-<uid>) â€” _probe_direct already resolves them in O(1) with 0 RAM!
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


def _windows_game_runtime(game: Path, os_key: str) -> bool:
    return os_key == "windows" or any((game / name).is_file() for name in ("fm.exe", "GameAssembly.dll"))


def _native_game_bundle(game: Path) -> Path | None:
    if game.suffix.lower() == ".app" and (game / "Contents" / "MacOS").is_dir():
        return game
    return next((app for app in game.glob("*.app") if (app / "Contents" / "MacOS").is_dir()), None)


def _loader_root(game: Path, os_key: str) -> Path:
    if os_key == "macos" and (bundle := _native_game_bundle(game)) is not None:
        for root in (bundle.parent, bundle, bundle / "Contents" / "MacOS"):
            if has_bepinex_core(root):
                return root
        return bundle.parent
    return game.parent if game.name.casefold() == "bepinex" else game


def format_bepinex_output_folder(
    exports_dir: Path, os_key: str | None = None, *, game_dir: Path | None = None
) -> str:
    """Format OutputFolder for de.electrohugin.fmviewexporter.cfg (handles Linux Proton & macOS CrossOver/Whisky Z:\\ mapping)."""
    key = os_key or detect_os_key()
    resolved = exports_dir.resolve()
    if key in ("linux", "macos") and (game_dir is None or _windows_game_runtime(game_dir, key)):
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
    fm_game_dir = normalize_fm_game_dir(fm_game_dir)
    key = os_key or detect_os_key()
    if fm_game_dir is None or not fm_game_dir.is_dir():
        raise FileNotFoundError(f"FM27 installation folder not found: {fm_game_dir}")
    loader_root = _loader_root(fm_game_dir, key)
    if not (_fm_dir_looks_valid(fm_game_dir) or _native_game_bundle(fm_game_dir) or (loader_root / "BepInEx").is_dir()):
        raise ValueError(f"Select the FM27 installation folder: {fm_game_dir}")
    exports_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = loader_root / BEPINEX_CFG_REL
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
    except PermissionError as exc:
        raise PermissionError(
            f"No write permission in:\n{fm_game_dir}\n\n"
            "Close Football Manager 27 if it is running, or run FMPY27 as Administrator to write the BepInEx config."
        ) from exc
    out_folder = format_bepinex_output_folder(exports_dir, key, game_dir=fm_game_dir)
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
    if (fm_dir / "BepInEx" / "core" / "BepInEx.Unity.IL2CPP.dll").is_file():
        return True
    if (fm_dir / "winhttp.dll").is_file():
        return (fm_dir / "doorstop_config.ini").is_file() and (fm_dir / "dotnet").is_dir()
    return (fm_dir / "libdoorstop.dylib").is_file() or (fm_dir / "run_bepinex.sh").is_file()


def has_fmviewexporter_plugin(fm_dir: Path) -> bool:
    return any(path.is_file() for path in (fm_dir / "BepInEx" / "plugins").rglob("FMViewExporter.dll"))


_fm_dir_has_bepinex_core = has_bepinex_core


def _fm_dir_looks_valid(fm_dir: Path) -> bool:
    return (
        (fm_dir / "fm.exe").is_file()
        or (fm_dir / "GameAssembly.dll").is_file()
        or (fm_dir / "fm_Data").is_dir()
    )


def check_local_exporter(fm_game_dir: str | Path | None = None) -> dict[str, Any]:
    """Inspect installed and bundled loader/plugin files without accessing the network."""
    key = detect_os_key()
    game = normalize_fm_game_dir(fm_game_dir)
    if game is None or not game.is_dir():
        try:
            game = detect_fm_game_dir(key)
        except (OSError, RuntimeError):
            game = None
    valid_game = bool(game and game.is_dir() and (
        _fm_dir_looks_valid(game) or _native_game_bundle(game) or has_bepinex_core(game)
    ))
    root = _loader_root(game, key) if valid_game and game else None
    core = bool(root and has_bepinex_core(root))
    plugin = bool(root and has_fmviewexporter_plugin(root))
    windows_game = bool(game and _windows_game_runtime(game, key))
    archive_key = "win-x64" if windows_game else f"{key}-x64"
    assets = vitals_root(LOGIC_DIR)
    loader_ready = bool(
        archive_key in _BUNDLED_BEPINEX_SHA256
        and (windows_game or platform.machine().lower() in ("amd64", "x86_64"))
        and ((assets / "bepinex" / f"{archive_key}.zip").is_file() or archive_key in _BUNDLED_BEPINEX_URLS)
    )
    exporter_ready = (assets / "fmviewexporter" / "FMViewExporter.dll").is_file() or bool(_BUNDLED_EXPORTER_URL)

    build = None
    plugin_hash = ""
    if core and root:
        loader_log = root / "BepInEx" / "LogOutput.log"
        try:
            with loader_log.open(encoding="utf-8", errors="replace") as stream:
                match = re.search(r"BepInEx\s+\d+(?:\.\d+)*-be\.(\d+)", stream.read(4096))
                if match:
                    build = int(match[1])
        except OSError:
            pass
        if plugin:
            paths = sorted((root / "BepInEx" / "plugins").rglob("FMViewExporter.dll"))
            if len(paths) == 1 and paths[0].is_file():
                try:
                    plugin_hash = hashlib.sha256(paths[0].read_bytes()).hexdigest()
                except OSError:
                    pass

    upgrade_available = bool(exporter_ready and plugin_hash in _UPGRADABLE_EXPORTER_SHA256)
    return {
        "bepinex": {
            "installed": core, "installed_build": build, "available": loader_ready,
            "bundled_build": _BUNDLED_BEPINEX_BUILD if loader_ready else None,
            "update_available": bool(loader_ready and build is not None and build < _BUNDLED_BEPINEX_BUILD),
        },
        "exporter": {
            "installed": plugin, "available": exporter_ready,
            "bundled_version": _BUNDLED_EXPORTER_VERSION if exporter_ready else "",
            "update_available": upgrade_available,
            "can_install": bool(valid_game and (core or loader_ready) and exporter_ready and (
                upgrade_available or not (core and plugin)
            )),
        },
    }


def _download_verified_bytes(url: str, expected_sha256: str, label: str) -> bytes:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "FMPY27"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ValueError(f"{label} checksum mismatch")
    return data


def _read_bundled_exporter() -> bytes:
    dll = vitals_root(LOGIC_DIR) / "fmviewexporter" / "FMViewExporter.dll"
    if dll.is_file():
        replacement = dll.read_bytes()
        if hashlib.sha256(replacement).hexdigest() != _BUNDLED_EXPORTER_SHA256:
            raise ValueError("Bundled FM View Exporter checksum mismatch")
        return replacement
    return _download_verified_bytes(_BUNDLED_EXPORTER_URL, _BUNDLED_EXPORTER_SHA256, "FM View Exporter")


def is_football_manager_running() -> bool:
    try:
        if os.name == "nt":
            result = subprocess.run(
                [str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tasklist.exe"),
                 "/FI", "IMAGENAME eq fm.exe", "/FO", "CSV", "/NH"],
                check=True, capture_output=True, text=True, errors="replace", timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            return any(line.casefold().startswith('"fm.exe",') for line in result.stdout.splitlines())
        result = subprocess.run(
            ["ps", "-A", "-o", "comm="],
            check=True, capture_output=True, text=True, errors="replace", timeout=5,
        )
        return any(
            Path(line.strip()).name.casefold() in {"fm", "fm.exe", "football manager 27"}
            for line in result.stdout.splitlines()
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"FMPY27 could not check whether Football Manager is running. {exc}") from exc


def upgrade_bundled_exporter(fm_game_dir: str | Path | None = None) -> bool:
    """Update a recognized exporter DLL in an existing BepInEx 6 IL2CPP installation."""
    game = normalize_fm_game_dir(fm_game_dir)
    if game is None or not game.is_dir():
        game = detect_fm_game_dir()
    if game is None:
        return False

    roots = [game]
    if game.name.casefold() == "bepinex":
        roots.append(game.parent)
    if game.suffix.casefold() == ".app":
        roots.extend((game.parent, game / "Contents" / "MacOS"))
    else:
        roots.extend(bundle / "Contents" / "MacOS" for bundle in game.glob("*.app"))

    destinations = set()
    for root in roots:
        bepinex = root / "BepInEx"
        if (bepinex / "core" / "BepInEx.Unity.IL2CPP.dll").is_file():
            destinations.update(
                file.resolve()
                for file in (bepinex / "plugins").rglob("FMViewExporter.dll")
                if file.is_file() and not file.is_symlink()
            )
    if len(destinations) != 1:
        return False
    destination = destinations.pop()

    with _EXPORTER_UPGRADE_LOCK:
        installed = destination.read_bytes()
        installed_hash = hashlib.sha256(installed).hexdigest()
        if installed_hash not in _UPGRADABLE_EXPORTER_SHA256:
            return False
        if is_football_manager_running():
            raise RuntimeError("Close Football Manager completely, then click Update FM View Exporter again.")
        replacement = _read_bundled_exporter()

        backup = destination.with_name(f"{destination.name}.fmpy27-{installed_hash[:12]}.bak")
        try:
            with backup.open("xb") as stream:
                stream.write(installed)
        except FileExistsError:
            pass

        with tempfile.NamedTemporaryFile(
            dir=destination.parent, prefix=".fmviewexporter-", suffix=".tmp", delete=False
        ) as staged:
            pending = Path(staged.name)
            try:
                staged.write(replacement)
                staged.close()
                shutil.copymode(destination, pending)
                # An external installer may have updated the DLL while this copy was staged.
                if destination.read_bytes() != installed:
                    return False
                try:
                    pending.replace(destination)
                except PermissionError as exc:
                    raise RuntimeError(f"FM View Exporter could not be replaced. Close Football Manager and retry. {exc}") from exc
            finally:
                pending.unlink(missing_ok=True)
    return True


def refresh_bundled_exporter(fm_game_dir: str | Path | None = None) -> None:
    """Apply the bundled exporter update to recognized older DLLs on startup."""
    try:
        if upgrade_bundled_exporter(fm_game_dir):
            print(f"[FMPY27] Updated FM View Exporter to {_BUNDLED_EXPORTER_VERSION}.", flush=True)
    except OSError as exc:
        print(
            f"[FMPY27] You are on a broken/older FM View Exporter (<= v1.0.1). "
            f"Please get an internet connection and restart the app to update to v{_BUNDLED_EXPORTER_VERSION}. ({exc})",
            file=sys.stderr,
            flush=True,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"[FMPY27] Exporter update will be retried next launch: {exc}", file=sys.stderr, flush=True)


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
                on_progress(f"Extracting BepInEx & FMViewExporter ({extracted}/{total_files} files)â€¦", pct)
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
    """Install the bundled loader and exporter components that are missing."""
    key = os_key or detect_os_key()

    def _emit(msg: str, pct: int) -> None:
        if on_progress is not None:
            on_progress(msg, pct)

    fm_game_dir = normalize_fm_game_dir(fm_game_dir)
    if fm_game_dir is None or not fm_game_dir.is_dir():
        raise FileNotFoundError(f"FM27 installation folder not found: {fm_game_dir}")
    if not (_fm_dir_looks_valid(fm_game_dir) or _native_game_bundle(fm_game_dir) or has_bepinex_core(fm_game_dir)):
        raise ValueError(f"Select the FM27 installation folder containing the game executable: {fm_game_dir}")

    windows_game = _windows_game_runtime(fm_game_dir, key)
    root = _loader_root(fm_game_dir, key)
    has_core = has_bepinex_core(root)
    _emit("Checking bundled FM View Exporterâ€¦", 8)
    plugin_target = root / BEPINEX_PLUGIN_REL
    if not has_fmviewexporter_plugin(root):
        replacement = _read_bundled_exporter()
    else:
        replacement = None

    files_extracted = 0
    if not has_core:
        if not windows_game and platform.machine().lower() not in ("amd64", "x86_64"):
            raise RuntimeError("The bundled native BepInEx loader requires an x64 game process. Use an existing compatible BepInEx loader for this FM installation.")
        archive_key = "win-x64" if windows_game else f"{key}-x64"
        archive = vitals_root(LOGIC_DIR) / "bepinex" / f"{archive_key}.zip"
        if archive.is_file():
            zip_bytes = archive.read_bytes()
            if hashlib.sha256(zip_bytes).hexdigest() != _BUNDLED_BEPINEX_SHA256[archive_key]:
                raise ValueError(f"Bundled BepInEx checksum mismatch: {archive.name}")
        else:
            _emit("Downloading BepInEx loaderâ€¦", 35)
            zip_bytes = _download_verified_bytes(
                _BUNDLED_BEPINEX_URLS[archive_key],
                _BUNDLED_BEPINEX_SHA256[archive_key],
                f"BepInEx ({archive_key})",
            )
        _emit("Installing bundled BepInEx loaderâ€¦", 78)
        files_extracted = _safe_extract_zip_bytes(
            zip_bytes, root, skip_rel_paths={BEPINEX_CFG_REL.as_posix()}, on_progress=_emit,
        )
        unity_archive = vitals_root(LOGIC_DIR) / "bepinex" / "unity" / "6000.3.18.zip"
        unity_cache = root / "BepInEx" / "unity-libs" / unity_archive.name
        if not unity_cache.exists():
            if unity_archive.is_file():
                unity_bytes = unity_archive.read_bytes()
                if hashlib.sha256(unity_bytes).hexdigest() != _BUNDLED_UNITY_LIBS_SHA256:
                    raise ValueError("Bundled Unity base libraries checksum mismatch")
            else:
                unity_bytes = _download_verified_bytes(
                    _BUNDLED_UNITY_LIBS_URL,
                    _BUNDLED_UNITY_LIBS_SHA256,
                    "Unity base libraries",
                )
            unity_cache.parent.mkdir(parents=True, exist_ok=True)
            with unity_cache.open("xb") as stream:
                stream.write(unity_bytes)
        script = root / "run_bepinex.sh"
        if not windows_game and script.is_file():
            script.chmod(script.stat().st_mode | stat.S_IXUSR)

    if replacement is not None:
        _emit("Installing bundled FM View Exporterâ€¦", 93)
        plugin_target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with plugin_target.open("xb") as stream:
                stream.write(replacement)
        except FileExistsError:
            pass
        else:
            files_extracted += 1

    _emit("Writing FM View Exporter configâ€¦", 94)
    cfg_path = write_bepinex_cfg(fm_game_dir, exports_dir, hotkey=hotkey, os_key=key)

    view_installed = False
    view_path_str = ""
    if install_view and cfg is not None and UID_VIEW_SRC.is_file():
        _emit("Installing 1-Column Unique ID View into FM27 views folderâ€¦", 97)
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
        "version": _BUNDLED_EXPORTER_VERSION,
        "package_name": "Bundled BepInEx and FM View Exporter",
        "mode": "plugin_only" if has_core else "full_bundle",
        "sha256_verified": replacement is not None or not has_core,
        "files_extracted": files_extracted,
        "fm_game_dir": str(fm_game_dir),
        "cfg_path": str(cfg_path),
        "view_installed": view_installed,
        "view_path": view_path_str,
        "needs_proton_override": key == "linux" and windows_game,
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
    has_fm_exe = bool(fm_exists and fm_resolved and (_fm_dir_looks_valid(fm_resolved) or _native_game_bundle(fm_resolved)))
    loader_root = _loader_root(fm_resolved, key) if fm_exists and fm_resolved else None
    has_bepinex_core = bool(loader_root and _fm_dir_has_bepinex_core(loader_root))
    has_plugin = bool(loader_root and has_fmviewexporter_plugin(loader_root))
    has_bepinex = bool(has_bepinex_core or has_plugin)
    cfg_path = (loader_root / BEPINEX_CFG_REL) if loader_root else None
    cfg_exists = bool(cfg_path and cfg_path.is_file())
    expected_out = format_bepinex_output_folder(exports_resolved, key, game_dir=fm_resolved)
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

