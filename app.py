# language: Python 3.12+, file: app.py, target: Cross-platform single-entry launcher for FMPY27 with preflight Python/venv/pip/version/VC++ checks
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from logic.vital_assets import install_missing_fmsave, vitals_root

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent
LOGIC = ROOT / "logic"
VENV_DIR = LOGIC / ".venv"
REQ_FILE = LOGIC / "requirements.txt"
UI_SCRIPT = LOGIC / "ui.py"
MIN_PYTHON = (3, 12)
PYTHON_DOWNLOAD_URL = "https://www.python.org/downloads/"
VCREDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
REQUIRED_IMPORTS: tuple[tuple[str, str], ...] = (
    ("fmsave", "fmsave"),
    ("PySide6.QtWidgets", "PySide6-Essentials"),
    ("PySide6.QtSvg", "PySide6-Essentials"),
)
DEFAULT_MIN_VERSIONS: dict[str, tuple[int, ...]] = {
    "fmsave": (0, 17, 1),
    "PySide6-Essentials": (6, 7, 0),
}


def _parse_ver_tuple(ver: str) -> tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", str(ver or ""))]
    return tuple(nums) if nums else (0,)


def _required_min_versions() -> dict[str, tuple[int, ...]]:
    """Read minimum package versions (>=) from logic/requirements.txt with safe defaults."""
    mins = dict(DEFAULT_MIN_VERSIONS)
    if REQ_FILE.is_file():
        try:
            for raw in REQ_FILE.read_text(encoding="utf-8").splitlines():
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                m = re.match(r"^([A-Za-z0-9_.-]+)\s*>=\s*([0-9][0-9A-Za-z._-]*)$", line)
                if m:
                    mins[m.group(1)] = _parse_ver_tuple(m.group(2))
        except Exception:
            pass
    return mins


def _show_error(title: str, message: str) -> None:
    """Print clear error to stderr and show a native dialog if running without an attached console."""
    full = f"\n[FMPY27] {title}\n{'-' * 60}\n{message}\n"
    print(full, file=sys.stderr, flush=True)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, f"FMPY27 — {title}", 0x10)
            return
        except Exception:
            pass
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(f"FMPY27 — {title}", message)
        root.destroy()
    except Exception:
        pass


def _venv_executables() -> tuple[Path, Path]:
    if os.name == "nt":
        py = VENV_DIR / "Scripts" / "python.exe"
        pyw = VENV_DIR / "Scripts" / "pythonw.exe"
        return py, pyw
    py = VENV_DIR / "bin" / "python"
    if not py.is_file():
        py3 = VENV_DIR / "bin" / "python3"
        if py3.is_file():
            py = py3
    return py, py


def _venv_is_healthy(venv_py: Path) -> bool:
    """Return True iff logic/.venv launches cleanly on Python 3.11+ and matches the current folder path."""
    if not venv_py.is_file():
        return False
    probe = (
        "import sys; "
        f"assert sys.version_info >= {MIN_PYTHON!r}; "
        "print(sys.prefix)"
    )
    try:
        res = subprocess.run(
            [str(venv_py), "-B", "-c", probe],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        return False
    if res.returncode != 0:
        return False
    reported = res.stdout.strip()
    if not reported:
        return False
    try:
        rep_norm = os.path.normcase(str(Path(reported).resolve()))
        exp_norm = os.path.normcase(str(VENV_DIR.resolve()))
        if rep_norm != exp_norm:
            return False
    except Exception:
        return False
    return True


def _preflight_host_python() -> bool:
    """Verify Python version, venv module, and pip/ensurepip before touching logic/.venv."""
    if sys.version_info < MIN_PYTHON:
        found = f"{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}"
        _show_error(
            "Python 3.11+ Required",
            f"FMPY27 requires Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer, "
            f"but you are running Python {found}.\n\n"
            f"Download the latest Python from:\n{PYTHON_DOWNLOAD_URL}\n\n"
            "IMPORTANT: On the Windows installer, make sure to check 'Add python.exe to PATH'!",
        )
        return False

    if importlib.util.find_spec("venv") is None:
        hint = (
            "On Debian/Ubuntu Linux, install it with:\n  sudo apt install python3-venv python3-pip"
            if sys.platform.startswith("linux")
            else f"Reinstall Python from {PYTHON_DOWNLOAD_URL} with standard library components enabled."
        )
        _show_error(
            "Missing Python 'venv' Module",
            f"Your Python installation is missing the built-in 'venv' module needed to set up FMPY27.\n\n{hint}",
        )
        return False

    has_pip = importlib.util.find_spec("pip") is not None
    has_ensurepip = importlib.util.find_spec("ensurepip") is not None
    if not has_pip and not has_ensurepip:
        hint = (
            "On Debian/Ubuntu Linux, install it with:\n  sudo apt install python3-pip python3-venv"
            if sys.platform.startswith("linux")
            else (
                f"Reinstall Python from {PYTHON_DOWNLOAD_URL}, enable 'pip' in Optional Features, "
                "and make sure 'Add python.exe to PATH' is checked."
            )
        )
        _show_error(
            "Missing Python Package Installer (pip)",
            f"Neither 'pip' nor 'ensurepip' was found in your Python installation, so required libraries cannot be installed.\n\n{hint}",
        )
        return False

    return True


def _ensure_venv_pip(venv_py: Path) -> bool:
    """Verify pip works inside logic/.venv, bootstrapping via ensurepip if missing."""
    try:
        chk = subprocess.run(
            [str(venv_py), "-B", "-m", "pip", "--version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if chk.returncode == 0:
            return True
    except Exception:
        pass

    print("[FMPY27] Bootstrapping pip inside virtual environment...", flush=True)
    try:
        boot = subprocess.run([str(venv_py), "-B", "-m", "ensurepip", "--upgrade"])
        if boot.returncode == 0:
            chk2 = subprocess.run(
                [str(venv_py), "-B", "-m", "pip", "--version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if chk2.returncode == 0:
                return True
    except Exception:
        pass

    _show_error(
        "pip Is Not Available in Virtual Environment",
        "FMPY27 created logic/.venv, but 'pip' could not be initialized.\n\n"
        f"Please reinstall Python from {PYTHON_DOWNLOAD_URL} with 'pip' enabled and 'Add python.exe to PATH' checked "
        "(or on Linux run: sudo apt install python3-venv python3-pip), then delete logic/.venv and run app.py again.",
    )
    return False


def _probe_runtime_packages(venv_py: Path) -> tuple[list[str], dict[str, str]]:
    """Probe imports AND minimum requirements.txt versions inside logic/.venv.

    Returns (missing_or_outdated_packages, error_map_by_module_or_pkg).
    """
    min_vers = _required_min_versions()
    probe = (
        "import importlib, importlib.metadata as md, json, re\n"
        f"req_imports = {list(REQUIRED_IMPORTS)!r}\n"
        f"min_vers = {min_vers!r}\n"
        "def _vt(s):\n"
        "    ns = [int(n) for n in re.findall(r'\\d+', str(s or ''))]\n"
        "    return tuple(ns) if ns else (0,)\n"
        "missing = []\n"
        "errors = {}\n"
        "for mod, pkg in req_imports:\n"
        "    try:\n"
        "        importlib.import_module(mod)\n"
        "    except Exception as exc:\n"
        "        errors[mod] = f'{type(exc).__name__}: {exc}'\n"
        "        if pkg not in missing:\n"
        "            missing.append(pkg)\n"
        "for pkg, min_t in min_vers.items():\n"
        "    if pkg in missing:\n"
        "        continue\n"
        "    ver = None\n"
        "    candidates = [pkg, 'PySide6'] if pkg.lower() == 'pyside6-essentials' else [pkg]\n"
        "    for cand in candidates:\n"
        "        try:\n"
        "            ver = md.version(cand)\n"
        "            break\n"
        "        except Exception:\n"
        "            pass\n"
        "    if ver is None or _vt(ver) < tuple(min_t):\n"
        "        req_s = '.'.join(str(x) for x in min_t)\n"
        "        errors[pkg] = f'Installed {ver or \"missing\"} < required >={req_s}'\n"
        "        missing.append(pkg)\n"
        "print(json.dumps({'missing': missing, 'errors': errors}))\n"
    )
    try:
        res = subprocess.run(
            [str(venv_py), "-B", "-c", probe],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as exc:
        all_pkgs = list(dict.fromkeys(pkg for _, pkg in REQUIRED_IMPORTS))
        return all_pkgs, {"venv": f"{type(exc).__name__}: {exc}"}

    if res.returncode != 0:
        all_pkgs = list(dict.fromkeys(pkg for _, pkg in REQUIRED_IMPORTS))
        detail = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
        return all_pkgs, {"venv": detail[:300]}

    try:
        payload = json.loads(res.stdout.strip().splitlines()[-1])
        missing = [str(x) for x in payload.get("missing", [])]
        errors = {str(k): str(v) for k, v in (payload.get("errors") or {}).items()}
        return missing, errors
    except Exception:
        all_pkgs = list(dict.fromkeys(pkg for _, pkg in REQUIRED_IMPORTS))
        return all_pkgs, {"probe": "Unexpected probe output"}


def _missing_runtime_packages(venv_py: Path) -> list[str]:
    """Check inside logic/.venv whether all required runtime libraries import and meet minimum versions."""
    missing, _ = _probe_runtime_packages(venv_py)
    return missing


def _looks_like_windows_vcredist_error(errors: dict[str, str]) -> bool:
    if os.name != "nt":
        return False
    blob = " ".join(errors.values()).lower()
    return any(tok in blob for tok in ("dll load failed", "vcruntime", "msvcp140", "api-ms-win-crt", "the specified module could not be found"))


_KEEP_QT_PYMODS_WIN = frozenset({"QtCore", "QtGui", "QtWidgets", "QtSvg"})
_KEEP_QT_PYMODS_POSIX = frozenset({"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtDBus"})
_KEEP_QT6_DLL_STEMS = frozenset({"qt6core", "qt6gui", "qt6widgets", "qt6svg"})
_KEEP_PLUGIN_DIRS_WIN = frozenset({"platforms", "styles", "iconengines", "imageformats"})
_KEEP_PLUGIN_DIRS_POSIX = frozenset({
    "platforms",
    "platforminputcontexts",
    "styles",
    "iconengines",
    "imageformats",
    "platformthemes",
    "xcbglintegrations",
    "egldeviceintegrations",
    "wayland-decoration-client",
    "wayland-graphics-integration-client",
    "wayland-shell-integration",
})
_KEEP_IMAGE_PLUGINS = ("qgif", "qico", "qjpeg", "qsvg", "qwebp")
_PRUNE_PYSIDE_DIRS_COMMON = (
    "qml",
    "translations",
    "doc",
    "glue",
    "include",
    "metatypes",
    "resources",
    "scripts",
    "typesystems",
    "Assistant.app",
    "Designer.app",
    "Linguist.app",
)


def _remove_path_bytes(target: Path) -> int:
    """Remove a file or directory tree if present and return approximate bytes freed."""
    try:
        if target.is_symlink() or target.is_file():
            sz = target.stat().st_size if not target.is_symlink() else 0
            target.unlink()
            return sz
        if target.is_dir():
            sz = sum(f.stat().st_size for f in target.rglob("*") if f.is_file() and not f.is_symlink())
            shutil.rmtree(target, ignore_errors=True)
            return sz
    except OSError:
        pass
    return 0


def _venv_site_packages(venv_dir: Path) -> Path | None:
    if os.name == "nt":
        return venv_dir / "Lib" / "site-packages"
    for lib_name in ("lib", "lib64"):
        lib_dir = venv_dir / lib_name
        if lib_dir.is_dir():
            found = next(lib_dir.glob("python*/site-packages"), None)
            if found is not None and found.is_dir():
                return found
    return None


def venv_needs_slim(venv_dir: Path = VENV_DIR) -> bool:
    """Fast O(1) check returning True if unused PySide6 QML/OpenGLSW bloat is still present on disk."""
    if not venv_dir.is_dir():
        return False
    sp = _venv_site_packages(venv_dir)
    if sp is None or not sp.is_dir():
        return False
    ps6 = sp / "PySide6"
    if not ps6.is_dir():
        return False
    return (
        (ps6 / "qml").is_dir()
        or (ps6 / "translations").is_dir()
        or (ps6 / "opengl32sw.dll").is_file()
        or (ps6 / "Qt" / "qml").is_dir()
    )


def slim_venv_bloat(venv_dir: Path = VENV_DIR, *, drop_pip: bool = True) -> int:
    """
    Surgically strip unused QML/Quick/Designer/OpenGLSW/translations/dev-tool bloat from
    logic/.venv while preserving 100% of QtCore/QtGui/QtWidgets/QtSvg runtime binaries and metadata.
    Returns total bytes reclaimed.
    """
    if not venv_dir.is_dir():
        return 0
    sp = _venv_site_packages(venv_dir)
    if sp is None or not sp.is_dir():
        return 0

    freed = 0
    ps6 = sp / "PySide6"
    if ps6.is_dir():
        for dname in _PRUNE_PYSIDE_DIRS_COMMON:
            freed += _remove_path_bytes(ps6 / dname)
        if os.name == "nt":
            freed += _remove_path_bytes(ps6 / "lib")
        else:
            qt_sub = ps6 / "Qt"
            if qt_sub.is_dir():
                for dname in ("qml", "translations", "libexec", "resources", "metatypes"):
                    freed += _remove_path_bytes(qt_sub / dname)

        keep_pymods = _KEEP_QT_PYMODS_WIN if os.name == "nt" else _KEEP_QT_PYMODS_POSIX
        for item in list(ps6.iterdir()):
            if not item.is_file():
                continue
            name = item.name
            low = name.lower()
            if low.endswith((".pyi", ".exe", ".lib")):
                freed += _remove_path_bytes(item)
                continue
            if low in ("opengl32sw.dll", "vcamp140.dll", "vcomp140.dll") or low.startswith(("pyside6qml", "libpyside6qml")):
                freed += _remove_path_bytes(item)
                continue
            if name.startswith("Qt") and (low.endswith(".pyd") or ".abi3." in low or low.endswith(".so")):
                mod_stem = name.split(".", 1)[0]
                if mod_stem not in keep_pymods:
                    freed += _remove_path_bytes(item)
                continue
            if os.name == "nt" and low.startswith("qt6") and low.endswith(".dll"):
                if item.stem.lower() not in _KEEP_QT6_DLL_STEMS:
                    freed += _remove_path_bytes(item)
                continue

        if os.name != "nt":
            qt_lib = ps6 / "Qt" / "lib"
            if qt_lib.is_dir():
                keep_so_prefixes = (
                    "libqt6core",
                    "libqt6gui",
                    "libqt6widgets",
                    "libqt6svg",
                    "libqt6dbus",
                    "libqt6xcbqpa",
                    "libqt6wayland",
                    "libqt6egl",
                    "libqt6opengl",
                    "libicu",
                )
                for so_item in list(qt_lib.iterdir()):
                    slow = so_item.name.lower()
                    if slow.startswith("libqt6") and not slow.startswith(keep_so_prefixes):
                        freed += _remove_path_bytes(so_item)

        keep_plug_dirs = _KEEP_PLUGIN_DIRS_WIN if os.name == "nt" else _KEEP_PLUGIN_DIRS_POSIX
        for plug_root in (ps6 / "plugins", ps6 / "Qt" / "plugins"):
            if not plug_root.is_dir():
                continue
            for pdir in list(plug_root.iterdir()):
                if pdir.is_dir() and pdir.name not in keep_plug_dirs:
                    freed += _remove_path_bytes(pdir)
            img_dir = plug_root / "imageformats"
            if img_dir.is_dir():
                for img_plug in list(img_dir.iterdir()):
                    if img_plug.is_file():
                        ilow = img_plug.stem.lower()
                        if not any(tok in ilow for tok in _KEEP_IMAGE_PLUGINS):
                            freed += _remove_path_bytes(img_plug)

    shib = sp / "shiboken6"
    if shib.is_dir():
        for stub in list(shib.glob("*.pyi")):
            freed += _remove_path_bytes(stub)

    if drop_pip and importlib.util.find_spec("ensurepip") is not None:
        freed += _remove_path_bytes(sp / "pip")
        for dist in list(sp.glob("pip-*.dist-info")):
            freed += _remove_path_bytes(dist)
        scripts_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
        if scripts_dir.is_dir():
            for pexe in list(scripts_dir.glob("pip*")):
                if pexe.is_file():
                    freed += _remove_path_bytes(pexe)

    fmsave_dir = sp / "fmsave"
    for pyc_dir in list(sp.rglob("__pycache__")):
        if not pyc_dir.is_relative_to(fmsave_dir):
            freed += _remove_path_bytes(pyc_dir)
    for app_pyc in (venv_dir.parent / "__pycache__", venv_dir.parent.parent / "__pycache__"):
        freed += _remove_path_bytes(app_pyc)

    # Trim dead entries from PySide6 RECORD so metadata stays compact AND accurate for future pip upgrades
    for dist_dir in sp.glob("*.dist-info"):
        if not dist_dir.name.lower().startswith("pyside6_essentials-"):
            continue
        rec = dist_dir / "RECORD"
        if rec.is_file():
            try:
                old_bytes = rec.stat().st_size
                kept_lines = []
                for line in rec.read_text(encoding="utf-8", errors="replace").splitlines():
                    rel_part = line.split(",", 1)[0].strip()
                    if rel_part and (sp / rel_part).exists():
                        kept_lines.append(line)
                new_txt = "\n".join(kept_lines) + ("\n" if kept_lines else "")
                rec.write_text(new_txt, encoding="utf-8")
                new_bytes = rec.stat().st_size
                if old_bytes > new_bytes:
                    freed += old_bytes - new_bytes
            except OSError:
                pass

    return freed


def _install_requirements(venv_py: Path) -> bool:
    """Install missing application dependencies, using local wheels for FMSave."""
    if not _ensure_venv_pip(venv_py):
        return False
    missing, _ = _probe_runtime_packages(venv_py)
    if "fmsave" in missing:
        print("[FMPY27] Installing FMSave from bundled wheels...", flush=True)
        try:
            install_missing_fmsave(venv_py, LOGIC)
        except (OSError, RuntimeError) as exc:
            _show_error("FMSave Installation Failed", str(exc))
            return False
    if "PySide6-Essentials" not in missing:
        return not _missing_runtime_packages(venv_py)

    qt_version = ".".join(str(n) for n in _required_min_versions()["PySide6-Essentials"])
    wheelhouse = vitals_root(LOGIC) / "qt"
    if not wheelhouse.is_dir():
        _show_error("PySide6-Essentials Missing", f"Place compatible PySide6-Essentials and shiboken6 wheels in {wheelhouse}, then run app.py again.")
        return False
    cmd = [
        str(venv_py), "-B", "-m", "pip", "--isolated", "install", "--no-index",
        "--disable-pip-version-check", "--only-binary=:all:", "--no-cache-dir",
        "--find-links", str(wheelhouse), f"PySide6-Essentials>={qt_version}",
    ]
    print("[FMPY27] Installing PySide6-Essentials from local wheels...", flush=True)
    tail_lines: list[str] = []
    proc = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                print(line, end="", flush=True)
                stripped = line.strip()
                if stripped:
                    tail_lines.append(stripped)
                    if len(tail_lines) > 10:
                        tail_lines.pop(0)
        finally:
            try:
                proc.stdout.close()
            except OSError:
                pass
        rc = proc.wait()
    except Exception as exc:
        rc = 1
        tail_lines.append(f"{type(exc).__name__}: {exc}")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                pass

    if rc != 0:
        detail = "\n".join(tail_lines[-5:])
        extra = f"\n\nDetails:\n{detail}" if detail else ""
        _show_error(
            "Package Installation Failed",
            "Could not install PySide6-Essentials.\n\n"
            "Please check:\n"
            "  1. The local Qt wheel folder contains compatible PySide6-Essentials and shiboken6 wheels.\n"
            "  2. No antivirus/firewall is blocking pip or logic/.venv.\n"
            f"  3. Python 3.11+ is installed cleanly from {PYTHON_DOWNLOAD_URL}."
            f"{extra}\n\n"
            "Then run app.py again.",
        )
        return False

    still_missing, errors = _probe_runtime_packages(venv_py)
    if still_missing:
        err_summary = "\n".join(f"  • {k}: {v}" for k, v in errors.items())
        if _looks_like_windows_vcredist_error(errors):
            _show_error(
                "Missing Microsoft Visual C++ Runtime",
                "PySide6 was installed, but Windows could not load its native Qt6 DLLs.\n\n"
                "This usually means the Microsoft Visual C++ Redistributable (x64) is not installed on this PC.\n\n"
                f"Download and install it from Microsoft:\n{VCREDIST_URL}\n\n"
                f"Details:\n{err_summary}\n\n"
                "Then run app.py again.",
            )
            return False
        _show_error(
            "Libraries Could Not Be Loaded",
            f"Installation finished, but these packages still could not be loaded: {', '.join(still_missing)}.\n\n"
            f"Details:\n{err_summary}\n\n"
            "Try deleting the logic/.venv folder and running app.py again.",
        )
        return False
    freed = slim_venv_bloat(VENV_DIR)
    if freed >= 1_048_576:
        print(f"[FMPY27] Reclaimed {freed / 1_048_576:.1f} MB of unused Qt6 runtime bloat.", flush=True)
    return True


def _create_fresh_venv() -> tuple[Path, Path] | None:
    if not _preflight_host_python():
        return None
    print(f"[FMPY27] Initializing Python environment in {VENV_DIR} ...", flush=True)
    try:
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV_DIR)])
    except Exception as exc:
        _show_error(
            "Could Not Create Virtual Environment",
            f"Failed to create virtual environment in {VENV_DIR}:\n{exc}\n\n"
            f"Ensure Python 3.11+ is installed cleanly from {PYTHON_DOWNLOAD_URL} with 'Add python.exe to PATH' checked.",
        )
        return None
    venv_py, venv_pyw = _venv_executables()
    if not venv_py.is_file():
        _show_error("Virtual Environment Incomplete", f"Python executable missing at {venv_py}.")
        return None
    if not _install_requirements(venv_py):
        return None
    return venv_py, venv_pyw


def _ensure_environment() -> tuple[Path, Path] | None:
    """Run full preflight checks, auto-rebuild stale/moved logic/.venv, and verify/install missing libraries."""
    venv_py, venv_pyw = _venv_executables()

    # Detect moved folder, uninstalled base Python, or incomplete logic/.venv and rebuild automatically.
    if VENV_DIR.exists() and not _venv_is_healthy(venv_py):
        try:
            in_self_venv = Path(sys.executable).resolve().is_relative_to(VENV_DIR.resolve())
        except Exception:
            in_self_venv = False
        if in_self_venv:
            _show_error(
                "Virtual Environment Needs Rebuild",
                f"The virtual environment at {VENV_DIR} is broken or was moved.\n\n"
                "Close FMPY27, delete the logic/.venv folder, and launch app.py with your system Python.",
            )
            return None
        if not _preflight_host_python():
            return None
        print("[FMPY27] Existing logic/.venv is broken or moved; rebuilding cleanly...", flush=True)
        try:
            shutil.rmtree(VENV_DIR)
        except Exception as exc:
            _show_error(
                "Could Not Rebuild Virtual Environment",
                f"Detected a broken/moved virtual environment at {VENV_DIR}, but could not remove it:\n{exc}\n\n"
                "Close any running FMPY27 instances, manually delete logic/.venv, and run app.py again.",
            )
            return None
        return _create_fresh_venv()

    if not venv_py.is_file():
        return _create_fresh_venv()

    # Even if .venv already exists, verify no required packages are missing or below requirements.txt minimums.
    missing, errors = _probe_runtime_packages(venv_py)
    if missing:
        if _looks_like_windows_vcredist_error(errors):
            err_summary = "\n".join(f"  • {k}: {v}" for k, v in errors.items())
            _show_error(
                "Missing Microsoft Visual C++ Runtime",
                "PySide6 is installed, but Windows could not load its native Qt6 DLLs.\n\n"
                f"Download and install the Microsoft Visual C++ Redistributable (x64):\n{VCREDIST_URL}\n\n"
                f"Details:\n{err_summary}\n\n"
                "Then run app.py again.",
            )
            return None
        print(f"[FMPY27] Missing/outdated required packages detected: {', '.join(missing)}. Installing...", flush=True)
        if not _install_requirements(venv_py):
            return None
    elif venv_needs_slim(VENV_DIR):
        freed = slim_venv_bloat(VENV_DIR)
        if freed >= 1_048_576:
            print(f"[FMPY27] Reclaimed {freed / 1_048_576:.1f} MB of unused Qt6 runtime bloat.", flush=True)

    return venv_py, venv_pyw


def _map_base_python_candidates(exe_path: Path, want_gui: bool) -> list[Path]:
    """Map a base Python executable path to matching pythonw/python candidate names (incl. 3.xx / 3.xxt)."""
    name = exe_path.name
    low = name.lower()
    raw: list[Path]
    if want_gui:
        if low.startswith("pythonw"):
            raw = [exe_path]
        elif low.startswith("python"):
            raw = [exe_path.with_name("pythonw" + name[6:]), exe_path.with_name("pythonw.exe")]
        else:
            raw = [exe_path.with_name("pythonw.exe")]
    else:
        if low.startswith("pythonw"):
            raw = [exe_path.with_name("python" + name[7:]), exe_path.with_name("python.exe")]
        elif low.startswith("python"):
            raw = [exe_path, exe_path.with_name("python.exe")]
        else:
            raw = [exe_path.with_name("python.exe")]
    out: list[Path] = []
    seen: set[str] = set()
    for p in raw:
        key = os.path.normcase(str(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _resolve_direct_venv_launch(venv_exe: Path, venv_dir: Path) -> tuple[Path, dict[str, str]]:
    """On Windows, launch the base Python binary directly with __PYVENV_LAUNCHER__ to bypass
    CPython's ~0.8 MB venvlauncher/venvwlauncher redirector stub process.

    Works universally across python.org, Microsoft Store, uv, pyenv-win, conda, virtualenv,
    and free-threaded builds, and falls back safely to venv_exe on POSIX or any unusual layout.
    """
    if os.name != "nt":
        return venv_exe, {}
    try:
        if not venv_exe.is_file():
            return venv_exe, {}
        venv_root = venv_dir.resolve()
        venv_exe_res = venv_exe.resolve()
        if not venv_exe_res.is_relative_to(venv_root):
            return venv_exe, {}
    except OSError:
        return venv_exe, {}

    cfg_path = venv_dir / "pyvenv.cfg"
    if not cfg_path.is_file():
        return venv_exe, {}

    want_gui = venv_exe.name.lower().startswith("pythonw")
    candidates: list[Path] = []

    # Priority 0: if currently running inside this exact venv, trust CPython's resolved sys._base_executable
    try:
        base_exec = getattr(sys, "_base_executable", "")
        if base_exec and os.path.normcase(str(Path(sys.prefix).resolve())) == os.path.normcase(str(venv_root)):
            candidates.extend(_map_base_python_candidates(Path(base_exec), want_gui))
    except OSError:
        pass

    # Priority 1 & 2: parse pyvenv.cfg (supports standard venv, uv, virtualenv, conda, pyenv-win, free-threaded)
    cfg: dict[str, str] = {}
    try:
        for raw_line in cfg_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" not in raw_line:
                continue
            k, v = raw_line.split("=", 1)
            k = k.strip().lower()
            v = v.strip().strip('"').strip("'")
            if k and v:
                cfg[k] = v
    except OSError:
        return venv_exe, {}

    for key in ("executable", "base-executable"):
        if key in cfg:
            candidates.extend(_map_base_python_candidates(Path(cfg[key]), want_gui))
    target_name = "pythonw.exe" if want_gui else "python.exe"
    for key in ("home", "base-prefix", "base-exec-prefix"):
        if key in cfg:
            candidates.append(Path(cfg[key]) / target_name)

    venv_exe_norm = os.path.normcase(str(venv_exe_res))
    seen: set[str] = set()
    for cand in candidates:
        ck = os.path.normcase(str(cand))
        if ck in seen:
            continue
        seen.add(ck)
        try:
            if not cand.is_file():
                continue
            cand_res = cand.resolve()
            if os.path.normcase(str(cand_res)) == venv_exe_norm:
                continue
            if cand_res.is_relative_to(venv_root):
                continue
            # Never redirect into another virtualenv's launcher stub
            if (cand_res.parent / "pyvenv.cfg").is_file() or (cand_res.parent.parent / "pyvenv.cfg").is_file():
                continue
            return cand, {"__PYVENV_LAUNCHER__": str(venv_exe.absolute())}
        except OSError:
            continue

    return venv_exe, {}


def _hide_root_metadata_files() -> None:
    names = ("AGENTS.md", "LOCAL-UPDATES.md", "README.md", "VERSION")
    try:
        if os.name == "nt":
            import ctypes
            k32 = ctypes.windll.kernel32
            for name in names:
                p = ROOT / name
                if p.is_file():
                    attrs = k32.GetFileAttributesW(str(p))
                    if attrs != -1 and not (attrs & 0x02):
                        k32.SetFileAttributesW(str(p), attrs | 0x02)
        elif sys.platform == "darwin":
            import stat
            uf_hidden = getattr(stat, "UF_HIDDEN", 0x8000)
            for name in names:
                p = ROOT / name
                if p.is_file():
                    flags = os.stat(p).st_flags
                    if not (flags & uf_hidden):
                        os.chflags(p, flags | uf_hidden)
        else:
            hidden_file = ROOT / ".hidden"
            existing = hidden_file.read_text(encoding="utf-8", errors="ignore").splitlines() if hidden_file.is_file() else []
            merged = list(dict.fromkeys([*existing, *(n for n in names if (ROOT / n).is_file())]))
            if merged and merged != existing:
                hidden_file.write_text("\n".join(merged) + "\n", encoding="utf-8")
    except Exception:
        pass


def main() -> int:
    _hide_root_metadata_files()
    vitals_root(LOGIC)
    args = sys.argv[1:]
    env_pair = _ensure_environment()
    if env_pair is None:
        return 1
    venv_py, venv_pyw = env_pair

    foreground = any(flag in args for flag in ("--no-browser", "--foreground", "-h", "--help"))
    if not foreground:
        runner = venv_pyw if (os.name == "nt" and venv_pyw.is_file()) else venv_py
        launch_exe, extra_env = _resolve_direct_venv_launch(runner, VENV_DIR)
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("__PYVENV_LAUNCHER__", None)
        env.update(extra_env)
        popen_kwargs: dict[str, object] = {
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = (
                subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.CREATE_NO_WINDOW
            )
        else:
            popen_kwargs["start_new_session"] = True
        try:
            subprocess.Popen([str(launch_exe), "-B", str(UI_SCRIPT), "--auto-exit", *args], **popen_kwargs)
        except OSError:
            if launch_exe == runner:
                raise
            env.pop("__PYVENV_LAUNCHER__", None)
            subprocess.Popen([str(runner), "-B", str(UI_SCRIPT), "--auto-exit", *args], **popen_kwargs)
        return 0

    if Path(sys.executable).resolve() != venv_py.resolve():
        launch_exe, extra_env = _resolve_direct_venv_launch(venv_py, VENV_DIR)
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("__PYVENV_LAUNCHER__", None)
        env.update(extra_env)
        try:
            return subprocess.call([str(launch_exe), "-B", str(UI_SCRIPT), *args], env=env)
        except OSError:
            if launch_exe == venv_py:
                raise
            env.pop("__PYVENV_LAUNCHER__", None)
            return subprocess.call([str(venv_py), "-B", str(UI_SCRIPT), *args], env=env)

    sys.path.insert(0, str(LOGIC))
    import ui  # noqa: E402

    return ui.main(args)


if __name__ == "__main__":
    raise SystemExit(main())
