# language: Python 3.11+, file: logic/setup_helper.py, target: Cross-platform OS path detection, BepInEx FM View Exporter config, and tutorial video helper
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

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

    def clear(self) -> None:
        with self._lock:
            self._dir_key = ""
            self._xml_index = None
            self._xml_built = False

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
                        sub_xml = Path(entry.path) / "config.xml"
                        if sub_xml.is_file():
                            xml_targets.append((sub_xml, entry.name))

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
        with self._lock:
            if self._dir_key != key:
                self._dir_key = key
                self._xml_index = None
                self._xml_built = False
            if not self._xml_built:
                self._xml_index = self._build_xml_index(root)
                self._xml_built = True
            idx = self._xml_index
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


def detect_os_key(platform_name: str | None = None) -> str:
    plat = (platform_name or sys.platform).lower()
    if plat.startswith("win"):
        return "windows"
    if plat == "darwin":
        return "macos"
    return "linux"


def os_label(os_key: str) -> str:
    return {"windows": "Windows", "macos": "macOS", "linux": "Linux"}.get(os_key, "Linux")


def resolve_app_path(raw: str | Path | None, default_rel: str = "") -> Path:
    text = str(raw or "").strip() or default_rel
    p = Path(text).expanduser()
    if not p.is_absolute():
        p = APP_ROOT / p
    return p.resolve()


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


def _steam_library_roots(os_key: str) -> list[Path]:
    home = Path.home()
    roots: list[Path] = []
    if os_key == "windows":
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        candidates = [Path(pf86) / "Steam", Path(pf) / "Steam"]
    elif os_key == "macos":
        candidates = [home / "Library" / "Application Support" / "Steam"]
    else:
        candidates = [
            home / ".local" / "share" / "Steam",
            home / ".steam" / "steam",
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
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
        candidates.extend([
            Path(r"C:\Program Files\Epic Games\FootballManager27"),
            Path(r"C:\Program Files\Epic Games\Football Manager 27"),
            Path(r"C:\XboxGames\Football Manager 27\Content"),
        ])
    elif key == "macos":
        candidates.append(Path("/Applications/Football Manager 27.app"))
    for p in candidates:
        if p.is_dir():
            return p
    return None


def format_bepinex_output_folder(exports_dir: Path, os_key: str | None = None) -> str:
    """Format OutputFolder for de.electrohugin.fmviewexporter.cfg (handles Linux Proton Z:\\ mapping)."""
    key = os_key or detect_os_key()
    resolved = exports_dir.resolve()
    if key == "linux":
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
    if not fm_game_dir.is_dir():
        raise FileNotFoundError(f"FM27 game folder not found: {fm_game_dir}")
    exports_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = fm_game_dir / BEPINEX_CFG_REL
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    out_folder = format_bepinex_output_folder(exports_dir, os_key)
    clean_hotkey = (hotkey or "F8").strip() or "F8"

    if cfg_path.is_file():
        # Preserve existing comments/extra keys while updating the essential export settings cleanly.
        updates = {
            ("export", "csvstyle"): "English",
            ("export", "outputfolder"): out_folder,
            ("export", "timestamp"): "true",
            ("export", "formats"): "CsvOnly",
            ("export", "scancolumns"): "false",
            ("export", "framesperstep"): "1",
            ("export", "rowsperstep"): "400",
            ("hotkeys", "export"): clean_hotkey,
        }
        lines = cfg_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        seen: set[tuple[str, str]] = set()
        cur_sec = ""
        new_lines: list[str] = []
        for line in lines:
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                cur_sec = s[1:-1].strip().lower()
                new_lines.append(line)
                continue
            if not s.startswith("#") and not s.startswith(";") and "=" in s:
                k = s.split("=", 1)[0].strip()
                pair = (cur_sec, k.lower())
                if pair in updates:
                    new_lines.append(f"{k} = {updates[pair]}")
                    seen.add(pair)
                    continue
            new_lines.append(line)
        if len(seen) < len(updates):
            cfg_path.write_text(render_bepinex_cfg(out_folder, clean_hotkey), encoding="utf-8")
        else:
            cfg_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    else:
        cfg_path.write_text(render_bepinex_cfg(out_folder, clean_hotkey), encoding="utf-8")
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


def probe_setup_status(cfg: dict[str, Any], os_key: str | None = None) -> dict[str, Any]:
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
    fm_raw = str(cfg.get("fm_game_dir") or "").strip()
    fm_resolved = resolve_app_path(fm_raw) if fm_raw else detected_game
    fm_exists = bool(fm_resolved and fm_resolved.is_dir())
    has_bepinex = bool(fm_exists and fm_resolved and (fm_resolved / "BepInEx").is_dir())
    has_plugin = bool(fm_exists and fm_resolved and (fm_resolved / BEPINEX_PLUGIN_REL).is_file())
    cfg_path = (fm_resolved / BEPINEX_CFG_REL) if fm_resolved else None
    cfg_exists = bool(cfg_path and cfg_path.is_file())
    expected_out = format_bepinex_output_folder(exports_resolved, key)
    cfg_output = ""
    cfg_hotkey = str(cfg.get("bepinex_hotkey") or "F8").strip() or "F8"
    cfg_matches = False
    if cfg_exists and cfg_path is not None:
        try:
            txt = cfg_path.read_text(encoding="utf-8", errors="ignore")
            cfg_output = _read_cfg_key(txt, "Export", "OutputFolder") or ""
            found_hk = _read_cfg_key(txt, "Hotkeys", "Export")
            if found_hk:
                cfg_hotkey = found_hk
            norm_a = cfg_output.strip().rstrip("\\/").lower()
            norm_b = expected_out.strip().rstrip("\\/").lower()
            cfg_matches = bool(norm_a and norm_a == norm_b)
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
            "has_bepinex": has_bepinex,
            "has_plugin": has_plugin,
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
    init_path = Path(initial_dir).expanduser() if initial_dir else Path.home()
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

