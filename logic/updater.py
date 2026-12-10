"""Local-only FMPY27 updates and app restart support."""

from __future__ import annotations

import copy
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable
import zipfile

APP_ROOT = Path(__file__).resolve().parent.parent
_MAX_ZIP_BYTES = 120 * 1024 * 1024
_MAX_EXTRACT_BYTES = 512 * 1024 * 1024
_SYNC_LOGIC_DIRS = ("qt_ui", "data", "guide", "views", "tests", "vitals")
_PRESERVE_MERGE_DIRS = ("exports", "exported_weighings", "logic/profiles", "logic/quick_filters")
_NEVER_TOUCH_ROOT_NAMES = frozenset({".git", "__pycache__"})
_NEVER_TOUCH_LOGIC_NAMES = frozenset({
    ".venv", "config.json", "shortlist.json", "save.db", "save.db-wal",
    "save.db-shm", "exports", "out", "__pycache__",
})


def update_folder(app_root: Path = APP_ROOT) -> Path:
    return app_root / "logic" / "vitals" / "updates"


def parse_version(raw: str | None) -> tuple[int, ...]:
    version = str(raw or "").strip()
    if not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", version):
        return ()
    return tuple(int(part) for part in version.removeprefix("v").split("."))


def read_local_app_version(app_root: Path = APP_ROOT) -> str:
    try:
        ver = (app_root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return ver.removeprefix("v") if parse_version(ver) else ""


def _archive_version(archive: Path) -> str:
    if archive.stat().st_size > _MAX_ZIP_BYTES:
        raise ValueError("Local update ZIP exceeds the 120 MiB limit")
    with zipfile.ZipFile(archive) as zf:
        for name in zf.namelist():
            parts = name.split("/")
            if parts[-1] != "VERSION" or len(parts) > 2:
                continue
            prefix = f"{parts[0]}/" if len(parts) == 2 else ""
            if f"{prefix}app.py" not in zf.namelist() or f"{prefix}logic/ui.py" not in zf.namelist():
                continue
            if zf.getinfo(name).file_size > 128:
                continue
            ver = zf.read(name).decode("utf-8").strip()
            if parse_version(ver):
                return ver.removeprefix("v")
    raise ValueError("ZIP is missing a valid FMPY27 app, UI, or VERSION file")


def check_local_app_update(app_root: Path = APP_ROOT) -> dict[str, Any]:
    folder = update_folder(app_root)
    current = read_local_app_version(app_root)
    installed = bool(current and (app_root / "app.py").is_file() and (app_root / "logic/ui.py").is_file())
    staged = []
    for candidate in folder.glob("*.zip"):
        if candidate.is_symlink() or not candidate.is_file():
            continue
        try:
            version = _archive_version(candidate)
        except (OSError, ValueError, zipfile.BadZipFile):
            continue
        staged.append((parse_version(version), candidate.name, version))
    _, name, latest = max(staged, default=((), "", ""))
    available = bool(name and (not installed or parse_version(latest) > parse_version(current)))
    if available:
        message = f"FMPY27 {latest} is available in the local update folder."
    elif name:
        message = f"The installed version matches or is newer than the staged ZIP."
    else:
        message = "Place an FMPY27 release or source ZIP in the local update folder."
    return {
        "installed": installed, "current_version": current, "latest_version": latest,
        "archive_name": name, "folder": str(folder), "update_available": available,
        "status": "update_available" if available else ("up_to_date" if name else "no_package"),
        "message": message,
    }


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    """Safely extract a local update ZIP (preventing zip-slip and zip bombs) and return its root folder."""
    dest_resolved = dest_dir.resolve()
    total_written = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.startswith("/") or ".." in Path(name).parts:
                raise RuntimeError(f"Unsafe path in update archive: {info.filename}")
            # Reject symlinks in archive for security
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            target = (dest_resolved / name).resolve()
            if dest_resolved != target and dest_resolved not in target.parents:
                raise RuntimeError(f"Unsafe target path in update archive: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        total_written += len(chunk)
                        if total_written > _MAX_EXTRACT_BYTES:
                            raise RuntimeError("Update archive exceeds maximum safe extracted size limit.")
                        dst.write(chunk)

    entries = [p for p in dest_resolved.iterdir() if p.is_dir()]
    if len(entries) == 1 and (entries[0] / "app.py").is_file():
        return entries[0]
    if (dest_resolved / "app.py").is_file():
        return dest_resolved
    raise RuntimeError("Update archive is missing app.py — aborting update cleanly.")


def _atomic_copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Skip rewrite when identical (avoids touching mapped native DLLs on Windows when unchanged)
    try:
        if dst.is_file() and dst.stat().st_size == src.stat().st_size and dst.read_bytes() == src.read_bytes():
            return
    except OSError:
        pass
    tmp = dst.parent / f".{dst.name}.upd_tmp"
    try:
        shutil.copy2(src, tmp)
        try:
            os.replace(tmp, dst)
        except PermissionError:
            # Windows allows renaming an in-use mapped DLL on the same volume before placing the new file
            old_bak = dst.parent / f"{dst.name}.old_upd"
            try:
                if old_bak.exists():
                    old_bak.unlink()
            except OSError:
                old_bak = dst.parent / f"{dst.name}.old_upd.{os.getpid()}.{time.time_ns()}"
            try:
                os.replace(dst, old_bak)
            except PermissionError:
                old_bak = dst.parent / f"{dst.name}.old_upd.{os.getpid()}.{time.time_ns()}"
                os.replace(dst, old_bak)
            os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _sync_managed_tree(src_dir: Path, dst_dir: Path, *, keep: tuple[str, ...] = ()) -> int:
    """Mirror an app-owned directory cleanly and prune obsolete files (zero leftovers)."""
    updated = 0
    dst_dir.mkdir(parents=True, exist_ok=True)
    kept_rels: set[Path] = set()

    for root, dirs, files in os.walk(src_dir):
        rel_root = Path(root).relative_to(src_dir)
        dirs[:] = [d for d in dirs if d != "__pycache__" and (rel_root.parts or d not in keep)]
        for fname in files:
            if fname.endswith(".pyc") or fname.endswith(".upd_tmp"):
                continue
            rel = rel_root / fname
            kept_rels.add(rel)
            _atomic_copy_file(Path(root) / fname, dst_dir / rel)
            updated += 1

    # Remove obsolete files & empty directories inside this strictly app-owned directory
    for root, dirs, files in os.walk(dst_dir, topdown=False):
        rpath = Path(root)
        rel_root = rpath.relative_to(dst_dir)
        if rel_root.parts and rel_root.parts[0] in keep:
            continue
        if rpath.name == "__pycache__":
            shutil.rmtree(rpath, ignore_errors=True)
            continue
        rel_root = rpath.relative_to(dst_dir)
        for fname in files:
            if ".old_upd" in fname:
                try:
                    (rpath / fname).unlink()
                except OSError:
                    pass
                continue
            rel = rel_root / fname
            if rel.parts[0] in keep:
                continue
            if rel not in kept_rels:
                try:
                    (rpath / fname).unlink()
                except OSError:
                    pass
        if rpath != dst_dir:
            try:
                if not any(rpath.iterdir()):
                    rpath.rmdir()
            except OSError:
                pass

    return updated


def _merge_missing_tree(src_dir: Path, dst_dir: Path) -> int:
    """Copy bundled files only when missing locally (preserves user edits & custom files)."""
    added = 0
    if not src_dir.is_dir():
        return 0
    dst_dir.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        rel_root = Path(root).relative_to(src_dir)
        for fname in files:
            dst_file = dst_dir / rel_root / fname
            if not dst_file.exists():
                _atomic_copy_file(Path(root) / fname, dst_file)
                added += 1
    return added


def apply_local_update(archive: Path, *, app_root: Path = APP_ROOT, expected_version: str = "") -> dict[str, Any]:
    """Apply a verified local ZIP and preserve user data and staged update packages."""
    archive = archive.resolve()
    if archive.parent != update_folder(app_root).resolve() or archive.suffix.lower() != ".zip":
        raise ValueError("Select a ZIP from the FMPY27 local update folder.")
    old_ver = read_local_app_version(app_root)
    new_ver = _archive_version(archive)
    if expected_version and new_ver != expected_version:
        raise ValueError("The staged update has changed. Check again before installing.")
    current_installed = (app_root / "app.py").is_file() and (app_root / "logic/ui.py").is_file()
    if current_installed and parse_version(new_ver) <= parse_version(old_ver):
        raise ValueError("The local ZIP must have a newer FMPY27 version.")
    with tempfile.TemporaryDirectory(prefix="fmpy27-local-update-") as scratch:
        src_root = _safe_extract_zip(archive, Path(scratch))
        src_logic = src_root / "logic"
        if read_local_app_version(src_root) != new_ver or not (src_logic / "ui.py").is_file():
            raise ValueError("The local update archive is incomplete or changed while being read.")
        dst_logic = app_root / "logic"
        dst_logic.mkdir(parents=True, exist_ok=True)
        files_updated = 0

        # 1. Sync root files (app.py, VERSION, README.md, etc.) — never touch hidden dirs/files like .git
        for item in src_root.iterdir():
            if item.name == "VERSION" or item.name in _NEVER_TOUCH_ROOT_NAMES or item.name.startswith("."):
                continue
            if item.is_file():
                _atomic_copy_file(item, app_root / item.name)
                files_updated += 1

        # 2. Sync direct files in logic/ (*.py, requirements.txt, README.md) and prune obsolete .py files
        new_logic_py: set[str] = set()
        for item in src_logic.iterdir():
            if item.name in _NEVER_TOUCH_LOGIC_NAMES or item.name.startswith("."):
                continue
            if item.is_file():
                if item.suffix == ".py":
                    new_logic_py.add(item.name)
                _atomic_copy_file(item, dst_logic / item.name)
                files_updated += 1
        for existing in dst_logic.iterdir():
            if existing.is_file() and existing.suffix == ".py" and existing.name not in new_logic_py:
                try:
                    existing.unlink()
                except OSError:
                    pass

        # 3. Mirror strictly app-owned subdirectories inside logic/ (and prune deleted files)
        for sub in _SYNC_LOGIC_DIRS:
            src_sub = src_logic / sub
            dst_sub = dst_logic / sub
            if sub == "vitals" and not src_sub.is_dir():
                src_sub = src_logic / "data" / "vitals-bootstrap"
            if src_sub.is_dir():
                keep = {"data": ("vitals-bootstrap",), "vitals": ("updates", "qt")}.get(sub, ())
                files_updated += _sync_managed_tree(src_sub, dst_sub, keep=keep)

        # Sync or remove logic/ui/ matching upstream cleanly
        src_webui = src_logic / "ui"
        dst_webui = dst_logic / "ui"
        if src_webui.is_dir():
            files_updated += _sync_managed_tree(src_webui, dst_webui)
        elif dst_webui.is_dir():
            shutil.rmtree(dst_webui, ignore_errors=True)

        # 4. Preserve user folders — only add missing bundled defaults
        for rel_merge in _PRESERVE_MERGE_DIRS:
            files_updated += _merge_missing_tree(src_root / rel_merge, app_root / rel_merge)

        # 5. Clean any stray __pycache__ inside app_root/logic (never touching .venv)
        for pyc in (app_root / "__pycache__", dst_logic / "__pycache__"):
            if pyc.is_dir():
                shutil.rmtree(pyc, ignore_errors=True)

        _atomic_copy_file(src_root / "VERSION", app_root / "VERSION")
    return {
        "ok": True, "old_version": old_ver, "new_version": new_ver,
        "files_updated": files_updated + 1, "restart_recommended": True,
    }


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


def spawn_restarted_app(app_root: Path = APP_ROOT) -> None:
    """Relaunch FMPY27 through its local startup checks."""
    launcher = app_root / "app.py"
    venv_dir = app_root / "logic" / ".venv"
    if os.name == "nt":
        pyw = venv_dir / "Scripts" / "pythonw.exe"
        py = venv_dir / "Scripts" / "python.exe"
        runner = pyw if pyw.is_file() else (py if py.is_file() else Path(sys.executable))
    else:
        py = venv_dir / "bin" / "python"
        runner = py if py.is_file() else Path(sys.executable)

    launch_exe, extra_env = _resolve_direct_venv_launch(runner, venv_dir)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("__PYVENV_LAUNCHER__", None)
    env.update(extra_env)
    popen_kwargs: dict[str, Any] = {
        "cwd": str(app_root),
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
        # Wait briefly for current process exit on Windows so old DLL locks / save.db flush cleanly before relaunch
        parent_pid = os.getpid()
        wait_helper = (
            "import ctypes, os, subprocess, time\n"
            f"pid = {parent_pid!r}\n"
            f"launch_exe = {str(launch_exe)!r}\n"
            f"fallback_exe = {str(runner)!r}\n"
            f"extra_env = {extra_env!r}\n"
            "k32 = ctypes.windll.kernel32\n"
            "k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]\n"
            "k32.OpenProcess.restype = ctypes.c_void_p\n"
            "k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]\n"
            "k32.WaitForSingleObject.restype = ctypes.c_uint32\n"
            "k32.CloseHandle.argtypes = [ctypes.c_void_p]\n"
            "k32.CloseHandle.restype = ctypes.c_int\n"
            "h = k32.OpenProcess(0x00100000, False, pid)\n"
            "if h:\n"
            "    k32.WaitForSingleObject(h, 8000)\n"
            "    k32.CloseHandle(h)\n"
            "time.sleep(0.2)\n"
            "env = dict(os.environ)\n"
            "env['PYTHONDONTWRITEBYTECODE'] = '1'\n"
            "env.pop('__PYVENV_LAUNCHER__', None)\n"
            "env.update(extra_env)\n"
            f"kw = {{'cwd': {str(app_root)!r}, 'env': env, 'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, "
            "'stderr': subprocess.DEVNULL, 'close_fds': True, "
            "'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}\n"
            "try:\n"
            f"    subprocess.Popen([launch_exe, '-B', {str(launcher)!r}], **kw)\n"
            "except OSError:\n"
            "    if launch_exe == fallback_exe:\n"
            "        raise\n"
            "    env.pop('__PYVENV_LAUNCHER__', None)\n"
            f"    subprocess.Popen([fallback_exe, '-B', {str(launcher)!r}], **kw)\n"
        )
        try:
            subprocess.Popen([str(launch_exe), "-B", "-c", wait_helper], **popen_kwargs)
        except OSError:
            if launch_exe == runner:
                raise
            env.pop("__PYVENV_LAUNCHER__", None)
            subprocess.Popen([str(runner), "-B", "-c", wait_helper], **popen_kwargs)
        return
    else:
        popen_kwargs["start_new_session"] = True

    subprocess.Popen([str(launch_exe), "-B", str(launcher)], **popen_kwargs)


class UpdateManager:
    """Check staged app archives and local dependencies, with one startup check."""

    def __init__(
        self, *, app_root: Path = APP_ROOT,
        dependency_status: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._app_root = app_root
        self._dependency_status = dependency_status or dict
        self._lock = threading.Lock()
        self._check_lock = threading.Lock()
        self._started_once = False
        self._on_status_changed: Callable[[dict[str, Any]], None] | None = None
        self._snapshot: dict[str, Any] = {
            "checked": False, "checking": False, "checked_at": 0,
            "has_updates": False, "update_count": 0, "restart_recommended": False,
            "app": {"current_version": read_local_app_version(app_root), "folder": str(update_folder(app_root))},
            "dependencies": {},
        }

    def set_on_status_changed(self, callback: Callable[[dict[str, Any]], None] | None) -> None:
        with self._lock:
            self._on_status_changed = callback

    def status(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._snapshot)

    def check_now(self) -> dict[str, Any]:
        with self._check_lock:
            with self._lock:
                self._snapshot["checking"] = True
            try:
                app = check_local_app_update(self._app_root)
                dependencies = self._dependency_status()
                with self._lock:
                    self._snapshot.update({
                        "checked": True, "checked_at": int(time.time()),
                        "has_updates": app["update_available"],
                        "update_count": int(app["update_available"]),
                        "app": app, "dependencies": dependencies,
                    })
            finally:
                with self._lock:
                    self._snapshot["checking"] = False
                    snap = copy.deepcopy(self._snapshot)
                    callback = self._on_status_changed
        if callback is not None:
            callback(snap)
        return snap

    def check_once_async(self) -> None:
        with self._lock:
            if self._started_once:
                return
            self._started_once = True
            self._snapshot["checking"] = True
        threading.Thread(target=self.check_now, daemon=True, name="fm27-local-update-check").start()

    def manual_install_app_update(self) -> dict[str, Any]:
        if self.status().get("restart_recommended"):
            raise ValueError("Restart FMPY27 before installing another update.")
        selected = self.status()["app"]
        if not selected.get("update_available"):
            selected = self.check_now()["app"]
        if not selected["update_available"]:
            raise ValueError("No newer local FMPY27 ZIP is available.")
        result = apply_local_update(
            update_folder(self._app_root) / selected["archive_name"],
            app_root=self._app_root, expected_version=selected["latest_version"],
        )
        with self._lock:
            self._snapshot["restart_recommended"] = True
        return {**result, "updates": self.check_now()}
