# language: Python 3.11+, file: logic/updater.py, target: Clean once-per-launch GitHub & PyPI update checker and zero-leftover installer
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib
import importlib.metadata
import json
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
import urllib.error
import urllib.request
import zipfile

# Single source of truth for paths, repo, and tracked runtime libraries.
LOGIC_DIR = Path(__file__).resolve().parent
APP_ROOT = LOGIC_DIR.parent
_VERSION_FILE = APP_ROOT / "VERSION"
_CONFIG_FILE = LOGIC_DIR / "config.json"

GITHUB_REPO = "yapayzekaitem-debug/fmpy27"
TRACKED_LIBRARIES: tuple[str, ...] = ("fmsave", "PySide6-Essentials")
_TRACKED_BY_LOWER: dict[str, str] = {p.lower(): p for p in TRACKED_LIBRARIES}

_HTTP_TIMEOUT_S = 4.0
_DOWNLOAD_TIMEOUT_S = 60.0
_MAX_ZIP_BYTES = 120 * 1024 * 1024  # 120 MB hard safety cap (compressed)
_MAX_EXTRACT_BYTES = 512 * 1024 * 1024  # 512 MB hard safety cap (decompressed)
_VER_NUM_RE = re.compile(r"[0-9]+")
_ALLOWED_DOWNLOAD_PREFIXES = (
    "https://api.github.com/repos/",
    "https://github.com/",
    "https://codeload.github.com/",
)

# Directories inside logic/ whose contents are strictly app-owned (synced & pruned cleanly)
_SYNC_LOGIC_DIRS: tuple[str, ...] = ("qt_ui", "data", "guide", "views", "tests")
# Directories containing user data: only add new bundled files if missing, NEVER overwrite or delete
_PRESERVE_MERGE_DIRS: tuple[str, ...] = ("exports", "exported_weighings", "logic/profiles", "logic/quick_filters")
# Paths that the updater must NEVER touch, overwrite, or delete
_NEVER_TOUCH_ROOT_NAMES = frozenset({".git", "__pycache__"})
_NEVER_TOUCH_LOGIC_NAMES = frozenset({
    ".venv",
    "config.json",
    "shortlist.json",
    "save.db",
    "save.db-wal",
    "save.db-shm",
    "exports",
    "out",
    "__pycache__",
})


def read_local_app_version(app_root: Path = APP_ROOT) -> str:
    vf = app_root / "VERSION"
    try:
        raw = vf.read_text(encoding="utf-8").strip().lstrip("vV")
        return raw or "1.0.0"
    except OSError:
        return "1.0.0"


APP_VERSION = read_local_app_version()


def _user_agent() -> str:
    return f"FMPY27/{read_local_app_version()}"


def parse_version(raw: str | None) -> tuple[int, ...]:
    text = str(raw or "").strip().lstrip("vV")
    nums = [int(m) for m in _VER_NUM_RE.findall(text)]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest: str | None, current: str | None) -> bool:
    if not latest or not current:
        return False
    a = parse_version(latest)
    b = parse_version(current)
    n = max(len(a), len(b))
    a_pad = a + (0,) * (n - len(a))
    b_pad = b + (0,) * (n - len(b))
    return a_pad > b_pad


def _read_local_commit(local_version: str, app_root: Path = APP_ROOT) -> str:
    """Return known local commit SHA (from local .git HEAD or previous in-app update metadata), or ''."""
    git_head = app_root / ".git" / "HEAD"
    try:
        if git_head.is_file():
            head_txt = git_head.read_text(encoding="utf-8").strip()
            if head_txt.startswith("ref:"):
                ref_rel = head_txt.split(":", 1)[1].strip()
                ref_file = app_root / ".git" / ref_rel
                if ref_file.is_file():
                    sha = ref_file.read_text(encoding="utf-8").strip()
                    if len(sha) >= 7:
                        return sha
                packed_refs = app_root / ".git" / "packed-refs"
                if packed_refs.is_file():
                    for line in packed_refs.read_text(encoding="utf-8", errors="replace").splitlines():
                        line = line.strip()
                        if not line or line.startswith("#") or line.startswith("^"):
                            continue
                        parts = line.split(None, 1)
                        if len(parts) == 2 and parts[1].strip() == ref_rel and len(parts[0]) >= 7:
                            return parts[0].strip()
            elif len(head_txt) >= 7:
                return head_txt
    except OSError:
        pass

    cfg_path = app_root / "logic" / "config.json"
    try:
        if cfg_path.is_file():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                saved_ver = str(cfg.get("installed_commit_version") or "").strip().lstrip("vV")
                saved_sha = str(cfg.get("installed_commit") or "").strip()
                if saved_sha and (not saved_ver or saved_ver == local_version):
                    return saved_sha
    except Exception:
        pass
    return ""


def _record_installed_commit(sha: str, version: str, app_root: Path = APP_ROOT) -> None:
    """Persist installed commit SHA inside logic/config.json atomically (zero extra files)."""
    if not sha:
        return
    cfg_path = app_root / "logic" / "config.json"
    try:
        data: dict[str, Any] = {}
        if cfg_path.is_file():
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        data["installed_commit"] = sha
        data["installed_commit_version"] = version
        tmp = cfg_path.with_suffix(".json.upd_tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, cfg_path)
    except Exception:
        try:
            tmp = cfg_path.with_suffix(".json.upd_tmp")
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _fetch_json(url: str, timeout: float = _HTTP_TIMEOUT_S) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _user_agent(),
            "Accept": "application/vnd.github+json, application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(262_144)
    data = json.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(data, dict):
        raise ValueError("Unexpected JSON payload")
    return data


def _fetch_text(url: str, timeout: float = _HTTP_TIMEOUT_S) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _user_agent()})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(16_384).decode("utf-8", errors="replace").strip()


def _installed_pkg_version(pkg: str) -> str:
    try:
        return importlib.metadata.version(pkg)
    except importlib.metadata.PackageNotFoundError:
        return ""


def check_github_release(
    repo: str = GITHUB_REPO,
    current_version: str | None = None,
    *,
    app_root: Path = APP_ROOT,
) -> dict[str, Any]:
    """Check GitHub for newer releases AND direct branch pushes (zero false positives)."""
    cur_ver = str(current_version or read_local_app_version(app_root)).strip().lstrip("vV") or "1.0.0"
    clean_repo = str(repo or "").strip().strip("/")
    is_placeholder = (
        not clean_repo
        or "/" not in clean_repo
        or clean_repo.upper().startswith("OWNER/")
        or "PLACEHOLDER" in clean_repo.upper()
    )
    if is_placeholder:
        return {
            "configured": False,
            "repo": clean_repo,
            "current_version": cur_ver,
            "latest_version": "",
            "update_available": False,
            "source": "",
            "download_url": "",
            "target_sha": "",
            "release_url": "",
            "release_name": "",
            "release_notes": "",
            "status": "placeholder",
            "message": "GitHub repository placeholder — set GITHUB_REPO in logic/updater.py.",
        }

    repo_url = f"https://github.com/{clean_repo}"
    releases_url = f"{repo_url}/releases"
    local_commit = _read_local_commit(cur_ver, app_root)

    rel_ver = ""
    rel_name = ""
    rel_notes = ""
    rel_url = releases_url
    rel_zip = ""
    rel_404 = False
    http_err_code: int | None = None

    # 1. Check latest GitHub Release (if published)
    try:
        rdata = _fetch_json(f"https://api.github.com/repos/{clean_repo}/releases/latest")
        tag = str(rdata.get("tag_name") or "").strip()
        rel_ver = tag.lstrip("vV")
        rel_name = str(rdata.get("name") or tag or (f"v{rel_ver}" if rel_ver else ""))
        rel_notes = str(rdata.get("body") or "").strip()
        if len(rel_notes) > 1200:
            rel_notes = rel_notes[:1200].rstrip() + "..."
        rel_url = str(rdata.get("html_url") or releases_url)
        rel_zip = str(rdata.get("zipball_url") or (f"https://api.github.com/repos/{clean_repo}/zipball/{tag}" if tag else ""))
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code == 404:
            rel_404 = True
        else:
            http_err_code = code
    except Exception as exc:
        return {
            "configured": True,
            "repo": clean_repo,
            "current_version": cur_ver,
            "latest_version": "",
            "update_available": False,
            "source": "",
            "download_url": "",
            "target_sha": "",
            "release_url": releases_url,
            "release_name": "",
            "release_notes": "",
            "status": "offline",
            "message": f"Could not reach GitHub ({exc.__class__.__name__}).",
        }

    # 2. Check default branch HEAD commit + exact-SHA VERSION file (catches pushes to main with 0s CDN delay!)
    branch_sha = ""
    branch_ver = ""
    branch_msg = ""
    branch_url = repo_url
    branch_404 = False

    if http_err_code is None:
        try:
            cdata = _fetch_json(f"https://api.github.com/repos/{clean_repo}/commits/HEAD")
            branch_sha = str(cdata.get("sha") or "").strip()
            branch_url = str(cdata.get("html_url") or repo_url)
            commit_obj = cdata.get("commit") if isinstance(cdata.get("commit"), dict) else {}
            branch_msg = str(commit_obj.get("message") or "").strip()
            if len(branch_msg) > 1200:
                branch_msg = branch_msg[:1200].rstrip() + "..."
            if branch_sha:
                try:
                    raw_v = _fetch_text(f"https://raw.githubusercontent.com/{clean_repo}/{branch_sha}/VERSION")
                    branch_ver = raw_v.splitlines()[0].strip().lstrip("vV") if raw_v else ""
                except Exception:
                    branch_ver = ""
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            if code == 404:
                branch_404 = True
            elif rel_404:
                http_err_code = code
        except Exception:
            # If release check succeeded, ignore transient branch-check failure
            if rel_404:
                return {
                    "configured": True,
                    "repo": clean_repo,
                    "current_version": cur_ver,
                    "latest_version": "",
                    "update_available": False,
                    "source": "",
                    "download_url": "",
                    "target_sha": "",
                    "release_url": releases_url,
                    "release_name": "",
                    "release_notes": "",
                    "status": "offline",
                    "message": "Could not reach GitHub.",
                }

    if http_err_code is not None and not rel_ver and not branch_sha:
        return {
            "configured": True,
            "repo": clean_repo,
            "current_version": cur_ver,
            "latest_version": "",
            "update_available": False,
            "source": "",
            "download_url": "",
            "target_sha": "",
            "release_url": releases_url,
            "release_name": "",
            "release_notes": "",
            "status": "error",
            "message": f"GitHub check failed (HTTP {http_err_code}).",
        }

    if rel_404 and branch_404:
        return {
            "configured": True,
            "repo": clean_repo,
            "current_version": cur_ver,
            "latest_version": "",
            "update_available": False,
            "source": "",
            "download_url": "",
            "target_sha": "",
            "release_url": repo_url,
            "release_name": "",
            "release_notes": "",
            "status": "not_published",
            "message": "GitHub repository is not published yet (or is private).",
        }

    branch_zip = f"https://api.github.com/repos/{clean_repo}/zipball/{branch_sha}" if branch_sha else ""
    rel_newer = bool(rel_ver) and is_newer_version(rel_ver, cur_ver)
    branch_newer = bool(branch_ver) and is_newer_version(branch_ver, cur_ver)

    # Prefer whichever published source is strictly newest
    if branch_newer and (not rel_newer or is_newer_version(branch_ver, rel_ver)):
        short = branch_sha[:7]
        return {
            "configured": True,
            "repo": clean_repo,
            "current_version": cur_ver,
            "latest_version": branch_ver,
            "update_available": True,
            "source": "branch",
            "download_url": branch_zip,
            "target_sha": branch_sha,
            "release_url": branch_url,
            "release_name": f"v{branch_ver} ({short})" if short else f"v{branch_ver}",
            "release_notes": branch_msg,
            "status": "update_available",
            "message": f"New version v{branch_ver} available on GitHub.",
        }

    if rel_newer:
        return {
            "configured": True,
            "repo": clean_repo,
            "current_version": cur_ver,
            "latest_version": rel_ver,
            "update_available": True,
            "source": "release",
            "download_url": rel_zip,
            "target_sha": branch_sha if (branch_ver == rel_ver) else "",
            "release_url": rel_url,
            "release_name": rel_name or f"v{rel_ver}",
            "release_notes": rel_notes,
            "status": "update_available",
            "message": f"New release v{rel_ver} available on GitHub.",
        }

    # If local commit is known (.git or previous in-app update) and GitHub has a newer push on the same version
    if (
        local_commit
        and branch_sha
        and branch_sha != local_commit
        and not is_newer_version(cur_ver, branch_ver or cur_ver)
    ):
        short = branch_sha[:7]
        first_line = branch_msg.splitlines()[0] if branch_msg else f"Update {short}"
        return {
            "configured": True,
            "repo": clean_repo,
            "current_version": cur_ver,
            "latest_version": branch_ver or cur_ver,
            "update_available": True,
            "source": "commit",
            "download_url": branch_zip,
            "target_sha": branch_sha,
            "release_url": branch_url,
            "release_name": f"Latest push ({short})",
            "release_notes": branch_msg,
            "status": "update_available",
            "message": f"New GitHub update ({short}): {first_line}",
        }

    latest_known = rel_ver or branch_ver or cur_ver
    return {
        "configured": True,
        "repo": clean_repo,
        "current_version": cur_ver,
        "latest_version": latest_known,
        "update_available": False,
        "source": "release" if rel_ver else ("branch" if branch_sha else ""),
        "download_url": "",
        "target_sha": branch_sha,
        "release_url": rel_url if rel_ver else repo_url,
        "release_name": rel_name,
        "release_notes": "",
        "status": "up_to_date",
        "message": f"Up to date (v{cur_ver}).",
    }


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    """Safely extract a GitHub zipball (preventing zip-slip and zip bombs) and return its root folder."""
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
    raise RuntimeError("Downloaded archive is missing app.py — aborting update cleanly.")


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


def _sync_managed_tree(src_dir: Path, dst_dir: Path) -> int:
    """Mirror an app-owned directory cleanly and prune obsolete files (zero leftovers)."""
    updated = 0
    dst_dir.mkdir(parents=True, exist_ok=True)
    kept_rels: set[Path] = set()

    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        rel_root = Path(root).relative_to(src_dir)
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


def apply_github_update(
    download_url: str,
    *,
    target_sha: str = "",
    app_root: Path = APP_ROOT,
    sync_requirements: bool = True,
) -> dict[str, Any]:
    """Download & install an app update from GitHub cleanly with zero leftovers and full user-data preservation."""
    url = str(download_url or "").strip()
    if not url or not any(url.startswith(p) for p in _ALLOWED_DOWNLOAD_PREFIXES):
        raise ValueError("Invalid GitHub update download URL.")

    old_ver = read_local_app_version(app_root)
    req_file = app_root / "logic" / "requirements.txt"
    old_req = req_file.read_text(encoding="utf-8") if req_file.is_file() else ""

    # Everything downloads & extracts strictly inside an OS temp dir that auto-deletes on exit (zero leftovers!)
    with tempfile.TemporaryDirectory(prefix="fmpy27_upd_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        zip_path = tmp_dir / "update.zip"
        extract_dir = tmp_dir / "extracted"

        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": _user_agent(),
                "Accept": "application/vnd.github+json, */*",
            },
        )
        total = 0
        with urllib.request.urlopen(req, timeout=_DOWNLOAD_TIMEOUT_S) as resp, open(zip_path, "wb") as out:
            while True:
                chunk = resp.read(65_536)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_ZIP_BYTES:
                    raise RuntimeError("Update archive exceeds 120 MB safety limit.")
                out.write(chunk)

        src_root = _safe_extract_zip(zip_path, extract_dir)
        src_logic = src_root / "logic"
        if not (src_root / "app.py").is_file() or not (src_logic / "ui.py").is_file():
            raise RuntimeError("Downloaded GitHub archive is incomplete (missing app.py or logic/ui.py).")

        dst_logic = app_root / "logic"
        dst_logic.mkdir(parents=True, exist_ok=True)
        files_updated = 0

        # 1. Sync root files (app.py, VERSION, README.md, etc.) — never touch hidden dirs/files like .git
        for item in src_root.iterdir():
            if item.name in _NEVER_TOUCH_ROOT_NAMES or item.name.startswith("."):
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
            if src_sub.is_dir():
                files_updated += _sync_managed_tree(src_sub, dst_sub)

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

    # Reclaim unused PySide6 QML/OpenGLSW bloat immediately if upgrading from an older unslimmed .venv
    _slim_venv_if_present(app_root)

    new_ver = read_local_app_version(app_root)
    if target_sha:
        _record_installed_commit(target_sha, new_ver, app_root)

    # 6. Check if requirements.txt changed (synced cleanly on restart so Windows DLLs are never locked!)
    new_req = req_file.read_text(encoding="utf-8") if req_file.is_file() else ""
    req_changed = bool(new_req.strip() and new_req != old_req)
    req_synced = False
    if sync_requirements and req_changed and os.name != "nt":
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        _ensure_pip_for_python(sys.executable, env)
        res = subprocess.run(
            [sys.executable, "-B", "-m", "pip", "install", "--no-cache-dir", "-r", str(req_file)],
            capture_output=True,
            text=True,
            env=env,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "pip requirements sync failed").strip().splitlines()
            raise RuntimeError(f"App updated, but dependency sync failed: {err[-1] if err else 'pip error'}")
        _slim_venv_if_present(app_root)
        importlib.invalidate_caches()
        req_synced = True

    return {
        "ok": True,
        "old_version": old_ver,
        "new_version": new_ver,
        "files_updated": files_updated,
        "requirements_changed": req_changed,
        "requirements_synced": req_synced,
        "restart_recommended": True,
    }


def check_pypi_library(pkg: str) -> dict[str, Any]:
    installed = _installed_pkg_version(pkg)
    pypi_url = f"https://pypi.org/project/{pkg}/"
    if not installed:
        return {
            "name": pkg,
            "installed": "",
            "latest": "",
            "update_available": False,
            "pypi_url": pypi_url,
            "status": "not_installed",
            "message": "Not installed in this environment.",
        }
    try:
        data = _fetch_json(f"https://pypi.org/pypi/{pkg}/json")
        latest = str((data.get("info") or {}).get("version") or "").strip()
        avail = is_newer_version(latest, installed)
        return {
            "name": pkg,
            "installed": installed,
            "latest": latest,
            "update_available": avail,
            "pypi_url": pypi_url,
            "status": "update_available" if avail else "up_to_date",
            "message": f"{installed} -> {latest} available" if avail else f"Up to date ({installed})",
        }
    except Exception as exc:
        return {
            "name": pkg,
            "installed": installed,
            "latest": "",
            "update_available": False,
            "pypi_url": pypi_url,
            "status": "offline",
            "message": f"Could not reach PyPI ({exc.__class__.__name__}).",
        }


def _ensure_pip_for_python(py_exe: str, env: dict[str, str], flags: int = 0) -> None:
    chk = subprocess.run(
        [py_exe, "-B", "-m", "pip", "--version"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        creationflags=flags,
    )
    if chk.returncode != 0:
        subprocess.run(
            [py_exe, "-B", "-m", "ensurepip", "--upgrade"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=flags,
        )


def _slim_venv_if_present(app_root: Path = APP_ROOT) -> None:
    venv_dir = app_root / "logic" / ".venv"
    app_py = app_root / "app.py"
    if not venv_dir.is_dir() or not app_py.is_file():
        return
    try:
        import importlib.util as _ilu
        sys.dont_write_bytecode = True
        spec = _ilu.spec_from_file_location("_fm_app_slim", app_py)
        if spec is not None and spec.loader is not None:
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "slim_venv_bloat"):
                mod.slim_venv_bloat(venv_dir)
    except Exception:
        pass


def upgrade_pypi_packages(packages: list[str]) -> dict[str, Any]:
    """Manually upgrade allowed runtime libraries cleanly with --no-cache-dir (zero leftovers)."""
    targets: list[str] = []
    for raw in packages:
        canon = _TRACKED_BY_LOWER.get(str(raw).strip().lower())
        if canon and canon not in targets:
            targets.append(canon)
    if not targets:
        raise ValueError(f"Only tracked runtime libraries can be upgraded: {', '.join(TRACKED_LIBRARIES)}")
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    _ensure_pip_for_python(sys.executable, env, flags)
    cmd = [sys.executable, "-B", "-m", "pip", "install", "--upgrade", "--no-cache-dir", *targets]
    res = subprocess.run(cmd, capture_output=True, text=True, env=env, creationflags=flags)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "pip upgrade failed").strip().splitlines()
        tail = err[-1] if err else "pip upgrade failed"
        raise RuntimeError(tail)
    _slim_venv_if_present(APP_ROOT)
    importlib.invalidate_caches()
    return {
        "ok": True,
        "upgraded": targets,
        "restart_recommended": True,
        "installed": {p: _installed_pkg_version(p) for p in TRACKED_LIBRARIES},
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


def spawn_restarted_app(app_root: Path = APP_ROOT, *, sync_requirements: bool = False) -> None:
    """Spawn a clean fresh instance of FMPY27 (optionally syncing requirements.txt after exit on Windows)."""
    if sync_requirements and (app_root / "logic" / "requirements.txt").is_file():
        _spawn_post_exit_pip_and_relaunch(
            pip_args=["-r", str(app_root / "logic" / "requirements.txt")],
            banner_desc="Syncing updated dependencies",
            app_root=app_root,
        )
        return

    ui_script = app_root / "logic" / "ui.py"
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
            f"    subprocess.Popen([launch_exe, '-B', {str(ui_script)!r}, '--auto-exit'], **kw)\n"
            "except OSError:\n"
            "    if launch_exe == fallback_exe:\n"
            "        raise\n"
            "    env.pop('__PYVENV_LAUNCHER__', None)\n"
            f"    subprocess.Popen([fallback_exe, '-B', {str(ui_script)!r}, '--auto-exit'], **kw)\n"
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

    subprocess.Popen([str(launch_exe), "-B", str(ui_script), "--auto-exit"], **popen_kwargs)


def _spawn_post_exit_pip_and_relaunch(
    *,
    pip_args: list[str],
    banner_desc: str,
    app_root: Path = APP_ROOT,
) -> None:
    """Wait for current process exit (releasing Windows DLL locks on Qt6/fmsave), run pip --no-cache-dir, and relaunch cleanly. Zero temp files."""
    venv_dir = app_root / "logic" / ".venv"
    if os.name == "nt":
        venv_py = venv_dir / "Scripts" / "python.exe"
        venv_pyw = venv_dir / "Scripts" / "pythonw.exe"
    else:
        venv_py = venv_dir / "bin" / "python"
        venv_pyw = venv_py
    py_exe = str(venv_py if venv_py.is_file() else Path(sys.executable))
    relaunch_path = venv_pyw if venv_pyw.is_file() else Path(py_exe)
    relaunch_direct, relaunch_extra_env = _resolve_direct_venv_launch(relaunch_path, venv_dir)
    relaunch_exe = str(relaunch_direct)
    relaunch_fallback = str(relaunch_path)
    ui_script = str(app_root / "logic" / "ui.py")
    parent_pid = os.getpid()

    helper = (
        "import ctypes, os, subprocess, sys, time\n"
        f"pid = {parent_pid!r}\n"
        f"py = {py_exe!r}\n"
        f"relaunch = {relaunch_exe!r}\n"
        f"relaunch_fallback = {relaunch_fallback!r}\n"
        f"relaunch_extra_env = {relaunch_extra_env!r}\n"
        f"ui_script = {ui_script!r}\n"
        f"cwd = {str(app_root)!r}\n"
        f"pip_args = {pip_args!r}\n"
        f"desc = {banner_desc!r}\n"
        "if os.name == 'nt':\n"
        "    try: ctypes.windll.kernel32.SetConsoleTitleW('FMPY27 — Updating')\n"
        "    except Exception: pass\n"
        "print('[FMPY27] Waiting for app window to close...', flush=True)\n"
        "if os.name == 'nt':\n"
        "    k32 = ctypes.windll.kernel32\n"
        "    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]\n"
        "    k32.OpenProcess.restype = ctypes.c_void_p\n"
        "    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]\n"
        "    k32.WaitForSingleObject.restype = ctypes.c_uint32\n"
        "    k32.CloseHandle.argtypes = [ctypes.c_void_p]\n"
        "    k32.CloseHandle.restype = ctypes.c_int\n"
        "    h = k32.OpenProcess(0x00100000, False, pid)\n"
        "    if h:\n"
        "        k32.WaitForSingleObject(h, 15000)\n"
        "        k32.CloseHandle(h)\n"
        "    time.sleep(0.4)\n"
        "else:\n"
        "    for _ in range(60):\n"
        "        try: os.kill(pid, 0); time.sleep(0.25)\n"
        "        except OSError: break\n"
        "print(f'[FMPY27] {desc} (please wait — FMPY27 will reopen automatically)...', flush=True)\n"
        "env = dict(os.environ)\n"
        "env['PYTHONDONTWRITEBYTECODE'] = '1'\n"
        "env.pop('__PYVENV_LAUNCHER__', None)\n"
        "chk = subprocess.run([py, '-B', '-m', 'pip', '--version'], cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "if chk.returncode != 0:\n"
        "    subprocess.run([py, '-B', '-m', 'ensurepip', '--upgrade'], cwd=cwd, env=env)\n"
        "res = subprocess.run([py, '-B', '-m', 'pip', 'install', '--no-cache-dir', *pip_args], cwd=cwd, env=env)\n"
        "if res.returncode == 0:\n"
        "    subprocess.run([py, '-B', '-c', 'import app; app.slim_venv_bloat()'], cwd=cwd, env=env)\n"
        "if res.returncode != 0:\n"
        "    msg = f'{desc} failed. Check your internet connection and try again.'\n"
        "    print(f'[FMPY27] ERROR: {msg}', flush=True)\n"
        "    if os.name == 'nt':\n"
        "        try: ctypes.windll.user32.MessageBoxW(0, msg, 'FMPY27 Updater', 0x10)\n"
        "        except Exception: pass\n"
        "print('[FMPY27] Relaunching FMPY27...', flush=True)\n"
        "relaunch_env = dict(env)\n"
        "relaunch_env.pop('__PYVENV_LAUNCHER__', None)\n"
        "relaunch_env.update(relaunch_extra_env)\n"
        "kw = {'cwd': cwd, 'env': relaunch_env, 'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'close_fds': True}\n"
        "if os.name == 'nt':\n"
        "    kw['creationflags'] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW\n"
        "else:\n"
        "    kw['start_new_session'] = True\n"
        "try:\n"
        "    subprocess.Popen([relaunch, '-B', ui_script, '--auto-exit'], **kw)\n"
        "except OSError:\n"
        "    if relaunch == relaunch_fallback:\n"
        "        raise\n"
        "    relaunch_env.pop('__PYVENV_LAUNCHER__', None)\n"
        "    subprocess.Popen([relaunch_fallback, '-B', ui_script, '--auto-exit'], **kw)\n"
    )

    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    popen_kwargs: dict[str, Any] = {
        "cwd": str(app_root),
        "env": env,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    subprocess.Popen([py_exe, "-B", "-c", helper], **popen_kwargs)


def spawn_library_upgrade_and_restart(
    packages: list[str],
    *,
    app_root: Path = APP_ROOT,
) -> list[str]:
    """Validate allowed libraries, launch post-exit pip upgrade helper, and relaunch cleanly."""
    targets: list[str] = []
    for raw in packages:
        canon = _TRACKED_BY_LOWER.get(str(raw).strip().lower())
        if canon and canon not in targets:
            targets.append(canon)
    if not targets:
        raise ValueError(f"Only tracked runtime libraries can be upgraded: {', '.join(TRACKED_LIBRARIES)}")
    _spawn_post_exit_pip_and_relaunch(
        pip_args=["--upgrade", *targets],
        banner_desc=f"Upgrading {', '.join(targets)}",
        app_root=app_root,
    )
    return targets


class UpdateManager:
    """In-memory, zero-disk-footprint update checker. Runs strictly once on startup unless manually triggered."""

    def __init__(self, *, repo: str = GITHUB_REPO, app_version: str | None = None) -> None:
        self._lock = threading.Lock()
        self._repo = repo
        self._app_version_override = app_version
        self._started_once = False
        self._checking = False
        self._on_status_changed: Callable[[dict[str, Any]], None] | None = None
        cur_v = app_version or read_local_app_version()
        self._snapshot: dict[str, Any] = {
            "checked": False,
            "checking": False,
            "checked_at": 0,
            "has_updates": False,
            "update_count": 0,
            "restart_recommended": False,
            "requirements_changed": False,
            "app": {
                "configured": True,
                "repo": self._repo,
                "current_version": cur_v,
                "latest_version": "",
                "update_available": False,
                "source": "",
                "download_url": "",
                "target_sha": "",
                "release_url": f"https://github.com/{self._repo}",
                "release_name": "",
                "release_notes": "",
                "status": "unchecked",
                "message": "Not checked yet.",
            },
            "libraries": [
                {
                    "name": pkg,
                    "installed": _installed_pkg_version(pkg),
                    "latest": "",
                    "update_available": False,
                    "pypi_url": f"https://pypi.org/project/{pkg}/",
                    "status": "unchecked",
                    "message": "Not checked yet.",
                }
                for pkg in TRACKED_LIBRARIES
            ],
        }

    def set_on_status_changed(self, callback: Callable[[dict[str, Any]], None] | None) -> None:
        with self._lock:
            self._on_status_changed = callback

    def _emit_changed(self, snap: dict[str, Any]) -> None:
        with self._lock:
            cb = self._on_status_changed
        if cb is not None:
            try:
                cb(snap)
            except Exception:
                pass

    def status(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._snapshot))

    def check_now(self) -> dict[str, Any]:
        with self._lock:
            self._checking = True
            self._snapshot["checking"] = True
            restart_flag = bool(self._snapshot.get("restart_recommended", False))
            req_changed_flag = bool(self._snapshot.get("requirements_changed", False))

        cur_ver = self._app_version_override or read_local_app_version()
        completed = False
        try:
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="fm27-upd") as pool:
                f_app = pool.submit(check_github_release, self._repo, cur_ver)
                f_libs = [pool.submit(check_pypi_library, pkg) for pkg in TRACKED_LIBRARIES]
                app_res = f_app.result()
                libs_res = [f.result() for f in f_libs]

            update_count = int(bool(app_res.get("update_available"))) + sum(
                1 for lib in libs_res if lib.get("update_available")
            )
            snap = {
                "checked": True,
                "checking": False,
                "checked_at": int(time.time()),
                "has_updates": update_count > 0,
                "update_count": update_count,
                "restart_recommended": restart_flag,
                "requirements_changed": req_changed_flag,
                "app": app_res,
                "libraries": libs_res,
            }
            with self._lock:
                self._checking = False
                self._snapshot = snap
                out = json.loads(json.dumps(self._snapshot))
            completed = True
            self._emit_changed(out)
            return out
        finally:
            if not completed:
                with self._lock:
                    self._checking = False
                    self._snapshot["checking"] = False

    def check_once_async(self) -> None:
        """Fire exactly one non-blocking background update check per app launch."""
        with self._lock:
            if self._started_once:
                return
            self._started_once = True
            self._checking = True
            self._snapshot["checking"] = True

        threading.Thread(target=self.check_now, daemon=True, name="fm27-update-check").start()

    def manual_install_app_update(self) -> dict[str, Any]:
        snap_now = self.status()
        app_info = snap_now.get("app") or {}
        if not app_info.get("update_available") or not app_info.get("download_url"):
            snap_now = self.check_now()
            app_info = snap_now.get("app") or {}
        if not app_info.get("update_available") or not app_info.get("download_url"):
            raise RuntimeError("FMPY27 is already up to date.")

        res = apply_github_update(
            str(app_info["download_url"]),
            target_sha=str(app_info.get("target_sha") or ""),
        )
        # Re-check so UI immediately reflects the newly installed version & clears app update badge
        self.check_now()
        with self._lock:
            self._snapshot["restart_recommended"] = True
            if res.get("requirements_changed") and not res.get("requirements_synced"):
                self._snapshot["requirements_changed"] = True
            out_snap = json.loads(json.dumps(self._snapshot))
        self._emit_changed(out_snap)
        return {**res, "updates": out_snap}

    def manual_upgrade_libraries(self, packages: list[str]) -> dict[str, Any]:
        res = upgrade_pypi_packages(packages)
        # Re-check cleanly so UI reflects exact new versions immediately.
        self.check_now()
        with self._lock:
            self._snapshot["restart_recommended"] = True
            out_snap = json.loads(json.dumps(self._snapshot))
        self._emit_changed(out_snap)
        return {**res, "updates": out_snap}
