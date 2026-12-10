"""GitHub and local FMPY27 updates and app restart support."""

from __future__ import annotations

import copy
import hashlib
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
from urllib.parse import urlsplit
import zipfile

APP_ROOT = Path(__file__).resolve().parent.parent
GITHUB_REPO = "yapayzekaitem-debug/fmpy27"
_HTTP_TIMEOUT_S = 4.0
_MAX_ZIP_BYTES = 120 * 1024 * 1024
_MAX_EXTRACT_BYTES = 512 * 1024 * 1024
_APP_UPDATE_SUFFIX = ".app-update"
_RELEASE_INDEX = b"FMPY27 release file SHA-256\n"
_GITHUB_DOWNLOAD_HOSTS = frozenset({
    "github.com", "api.github.com", "codeload.github.com",
    "release-assets.githubusercontent.com", "objects.githubusercontent.com",
})
_APP_UPDATE_MANIFEST = b"FMPY27 offline bundle SHA-256\n"
_BUNDLE_LAYOUTS = (Path("logic/vitals"), Path("logic/data/vitals-bootstrap"))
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
        ver = (app_root / "VERSION").read_text(encoding="utf-8-sig").strip()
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


def _user_agent() -> str:
    return f"FMPY27/{read_local_app_version()}"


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


def check_github_release(
    repo: str = GITHUB_REPO,
    current_version: str | None = None,
    *,
    app_root: Path = APP_ROOT,
) -> dict[str, Any]:
    """Check GitHub for newer GitHub releases and version bumps on the default branch."""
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
            "message": "GitHub repository placeholder Ã¢â‚¬â€ set GITHUB_REPO in logic/updater.py.",
        }

    repo_url = f"https://github.com/{clean_repo}"
    releases_url = f"{repo_url}/releases"

    rel_ver = ""
    rel_name = ""
    rel_notes = ""
    rel_url = releases_url
    rel_zip = ""
    rel_app_update = ""
    rel_404 = False
    http_err_code: int | None = None

    # 1. Check latest GitHub Release (if published)
    try:
        rdata = _fetch_json(f"https://api.github.com/repos/{clean_repo}/releases/latest")
        tag = str(rdata.get("tag_name") or "").strip()
        rel_ver = tag.removeprefix("v") if parse_version(tag) else ""
        rel_name = str(rdata.get("name") or tag or (f"v{rel_ver}" if rel_ver else ""))
        rel_notes = str(rdata.get("body") or "").strip()
        if len(rel_notes) > 1200:
            rel_notes = rel_notes[:1200].rstrip() + "..."
        rel_url = str(rdata.get("html_url") or releases_url)
        if rel_ver:
            archive_name = "FMPY27.zip" if "FMPY27.zip" in {a.get("name") for a in rdata.get("assets", [])} else f"FMPY27-v{rel_ver}.zip"
            app_update_name = f"FMPY27{_APP_UPDATE_SUFFIX}" if f"FMPY27{_APP_UPDATE_SUFFIX}" in {a.get("name") for a in rdata.get("assets", [])} else f"FMPY27-v{rel_ver}{_APP_UPDATE_SUFFIX}"
            asset_names = {asset.get("name") for asset in rdata.get("assets", [])}
            if app_update_name in asset_names:
                rel_app_update = f"{repo_url}/releases/download/{tag}/{app_update_name}"
            if archive_name in asset_names:
                rel_zip = f"{repo_url}/releases/download/{tag}/{archive_name}"
            else:
                rel_zip = f"https://api.github.com/repos/{clean_repo}/zipball/{tag}"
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
            if re.fullmatch(r"[0-9a-f]{40}", branch_sha):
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
    rel_newer = bool(parse_version(rel_ver) > parse_version(cur_ver))
    branch_newer = bool(parse_version(branch_ver) > parse_version(cur_ver))

    # Prefer whichever published source is strictly newest
    if branch_newer and (not rel_newer or parse_version(branch_ver) > parse_version(rel_ver)):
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
            "app_update_url": rel_app_update,
            "target_sha": branch_sha if (branch_ver == rel_ver) else "",
            "release_url": rel_url,
            "release_name": rel_name or f"v{rel_ver}",
            "release_notes": rel_notes,
            "status": "update_available",
            "message": f"New release v{rel_ver} available on GitHub.",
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


def _offline_bundle_root(app_root: Path) -> Path:
    installed, bootstrap = (app_root / path for path in _BUNDLE_LAYOUTS)
    if (installed / "fmsave").is_dir() or not bootstrap.is_dir():
        return installed
    return bootstrap


def _offline_bundle_hashes(root: Path) -> dict[str, str]:
    hashes = {}
    for folder, dirs, files in os.walk(root):
        directory = Path(folder)
        if directory == root:
            dirs[:] = [name for name in dirs if name not in {"updates", "qt"}]
        for name in files:
            path = directory / name
            with path.open("rb") as stream:
                hashes[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def build_app_update_archive(source: Path, output: Path) -> None:
    """Package app files with checksums for the offline setup files they require."""
    hashes = _offline_bundle_hashes(_offline_bundle_root(source))
    if not hashes:
        raise ValueError("An app-only update requires a complete source bundle.")
    manifest = _APP_UPDATE_MANIFEST + json.dumps(hashes, sort_keys=True).encode("utf-8")
    if len(manifest) > zipfile.ZIP_MAX_COMMENT:
        raise ValueError("The offline bundle manifest exceeds the ZIP comment limit.")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for folder, dirs, files in os.walk(source):
            directory = Path(folder)
            dirs[:] = [name for name in dirs if (directory / name).relative_to(source) not in _BUNDLE_LAYOUTS]
            for name in files:
                path = directory / name
                archive.write(path, path.relative_to(source.parent).as_posix())
        archive.comment = manifest


def _app_update_matches_bundle(archive: Path, app_root: Path, version: str) -> bool:
    if _archive_version(archive) != version:
        return False
    with zipfile.ZipFile(archive) as package:
        comment = package.comment
    if not comment.startswith(_APP_UPDATE_MANIFEST):
        return False
    hashes = json.loads(comment[len(_APP_UPDATE_MANIFEST):])
    return bool(hashes and hashes == _offline_bundle_hashes(_offline_bundle_root(app_root)))


def index_release_archive(archive_path: Any) -> None:
    """Record the content hash of each ZIP member for selective GitHub downloads."""
    with zipfile.ZipFile(archive_path, "a") as package:
        hashes = {}
        for info in package.infolist():
            if not info.is_dir():
                with package.open(info) as stream:
                    hashes[info.filename] = hashlib.file_digest(stream, "sha256").hexdigest()
        manifest = _RELEASE_INDEX + json.dumps(hashes, separators=(",", ":"), sort_keys=True).encode("utf-8")
        if len(manifest) <= zipfile.ZIP_MAX_COMMENT:
            package.comment = manifest


class _GitHubZipRanges:
    """Read ZIP metadata and selected ZIP members using HTTP byte ranges."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.position = 0
        self.size = 0
        self.window_offset, self.window = self._range("-65557")
        if self.window_offset + len(self.window) != self.size:
            raise ValueError("GitHub returned an incomplete ZIP tail.")
        self.tail_offset, self.tail = self.window_offset, self.window

    def _range(self, span: str) -> tuple[int, bytes]:
        request = urllib.request.Request(self.url, headers={
            "User-Agent": _user_agent(), "Range": f"bytes={span}", "Accept-Encoding": "identity",
        })
        with urllib.request.urlopen(request, timeout=30) as response:
            target = urlsplit(response.geturl())
            if target.scheme != "https" or target.hostname not in _GITHUB_DOWNLOAD_HOSTS:
                raise ValueError("GitHub returned an unexpected update download location.")
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
            if response.status != 206 or not match:
                raise ValueError("The GitHub ZIP does not support selective downloads.")
            start, end, size = map(int, match.groups())
            if not 0 <= start <= end < size <= _MAX_ZIP_BYTES or (self.size and self.size != size):
                raise ValueError("The GitHub ZIP changed during the download.")
            if (span.startswith("-") and start != max(0, size - int(span[1:]))) or (
                not span.startswith("-") and span != f"{start}-{end}"
            ):
                raise ValueError("GitHub returned unexpected ZIP bytes.")
            body = response.read(end - start + 2)
            if len(body) != end - start + 1:
                raise ValueError("GitHub returned an incomplete ZIP range.")
            self.size = size
            return start, body

    def tell(self) -> int:
        return self.position

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        origin = {0: 0, 1: self.position, 2: self.size}[whence]
        self.position = origin + offset
        if self.position < 0:
            raise OSError("Negative ZIP seek.")
        return self.position

    def read(self, size: int = -1) -> bytes:
        start = self.position
        end = self.size if size < 0 else min(self.size, start + size)
        if end <= start:
            return b""
        self.position = end
        for offset, data in ((self.window_offset, self.window), (self.tail_offset, self.tail)):
            if offset <= start and end <= offset + len(data):
                return data[start - offset:end - offset]
        return self._range(f"{start}-{end - 1}")[1]

    def prefetch_member(self, info: zipfile.ZipInfo) -> None:
        start = info.header_offset
        self.seek(start)
        header = self.read(30)
        if len(header) != 30 or header[:4] != b"PK\x03\x04":
            raise zipfile.BadZipFile("Invalid ZIP member header.")
        extra = int.from_bytes(header[-4:-2], "little") + int.from_bytes(header[-2:], "little")
        end = start + 30 + extra + info.compress_size
        if end > self.size:
            raise zipfile.BadZipFile("Incomplete ZIP member.")
        self.window_offset, self.window = self._range(f"{start}-{end - 1}")
        self.seek(start)


def _reusable_file(app_root: Path, member_name: str, digest: str, size: int) -> bytes | None:
    # Release archives use FMPY27/ as the top-level directory.
    root, slash, path = member_name.partition("/")
    if root != "FMPY27" or not slash:
        return None
    relative = Path(path)
    local = app_root / relative
    bootstrap = _BUNDLE_LAYOUTS[1]
    if relative.is_relative_to(bootstrap):
        installed = app_root / _BUNDLE_LAYOUTS[0] / relative.relative_to(bootstrap)
        if installed.is_file():
            local = installed
    try:
        if not local.resolve().is_relative_to(app_root.resolve()) or local.stat().st_size != size:
            return None
        data = local.read_bytes()
    except OSError:
        return None
    return data if hashlib.sha256(data).hexdigest() == digest else None


def _download_github_update(url: str, archive: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": _user_agent()})
    with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as out:
        target = urlsplit(response.geturl())
        if target.scheme != "https" or target.hostname not in _GITHUB_DOWNLOAD_HOSTS:
            raise ValueError("GitHub returned an unexpected update download location.")
        size = 0
        while chunk := response.read(65536):
            size += len(chunk)
            if size > _MAX_ZIP_BYTES:
                raise ValueError("GitHub update ZIP exceeds the 120 MiB limit.")
            out.write(chunk)


def _safe_extract_zip(
    zip_path: Path | _GitHubZipRanges, dest_dir: Path, *, reuse_app_root: Path | None = None,
) -> Path:
    """Safely extract a local update ZIP (preventing zip-slip and zip bombs) and return its root folder."""
    dest_resolved = dest_dir.resolve()
    total_written = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        hashes = {}
        if reuse_app_root is not None:
            if not zf.comment.startswith(_RELEASE_INDEX):
                raise ValueError("The release has no selective download index.")
            hashes = json.loads(zf.comment[len(_RELEASE_INDEX):])
            if not isinstance(hashes, dict) or set(hashes) != {i.filename for i in zf.infolist() if not i.is_dir()}:
                raise ValueError("The release index does not match its ZIP.")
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
                total_written += info.file_size
                if total_written > _MAX_EXTRACT_BYTES:
                    raise RuntimeError("Update archive exceeds maximum safe extracted size limit.")
                target.parent.mkdir(parents=True, exist_ok=True)
                digest = hashes.get(info.filename)
                if reuse_app_root is not None:
                    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                        raise ValueError("Invalid release file checksum.")
                    existing = _reusable_file(reuse_app_root, name, digest, info.file_size)
                    if existing is not None:
                        target.write_bytes(existing)
                        continue
                if isinstance(zip_path, _GitHubZipRanges):
                    zip_path.prefetch_member(info)
                with zf.open(info, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=65536)
                if digest is not None:
                    with target.open("rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                            raise ValueError(f"Release file checksum mismatch: {name}")

    entries = [p for p in dest_resolved.iterdir() if p.is_dir()]
    if len(entries) == 1 and (entries[0] / "app.py").is_file():
        return entries[0]
    if (dest_resolved / "app.py").is_file():
        return dest_resolved
    raise RuntimeError("Update archive is missing app.py Ã¢â‚¬â€ aborting update cleanly.")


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
    return _apply_update_archive(archive, app_root=app_root, expected_version=expected_version)


def _apply_update_archive(
    archive: Path, *, app_root: Path, expected_version: str, app_only: bool = False,
) -> dict[str, Any]:
    new_ver = _archive_version(archive)
    if expected_version and new_ver != expected_version:
        raise ValueError("The staged update has changed. Check again before installing.")
    with zipfile.ZipFile(archive) as package:
        if package.comment.startswith(_APP_UPDATE_MANIFEST) and not app_only:
            raise ValueError("Use Check for Updates for an app-only download, or stage the full release ZIP.")
    with tempfile.TemporaryDirectory(prefix="fmpy27-local-update-") as scratch:
        src_root = _safe_extract_zip(archive, Path(scratch))
        return _apply_update_source(src_root, app_root=app_root, new_ver=new_ver, app_only=app_only)


def _apply_update_source(
    src_root: Path, *, app_root: Path, new_ver: str, app_only: bool = False,
) -> dict[str, Any]:
    old_ver = read_local_app_version(app_root)
    current_installed = (app_root / "app.py").is_file() and (app_root / "logic/ui.py").is_file()
    if current_installed and parse_version(new_ver) <= parse_version(old_ver):
        raise ValueError("The local ZIP must have a newer FMPY27 version.")
    src_logic = src_root / "logic"
    if app_only and any((src_root / path).exists() for path in _BUNDLE_LAYOUTS):
        raise ValueError("An app-only update cannot replace the offline bundle.")
    if read_local_app_version(src_root) != new_ver or not (src_logic / "ui.py").is_file():
        raise ValueError("The local update archive is incomplete or changed while being read.")
    dst_logic = app_root / "logic"
    dst_logic.mkdir(parents=True, exist_ok=True)
    files_updated = 0

    # 1. Sync root files (app.py, VERSION, README.md, etc.) Ã¢â‚¬â€ never touch hidden dirs/files like .git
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

    # 4. Preserve user folders Ã¢â‚¬â€ only add missing bundled defaults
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
    """Check GitHub releases, staged app archives, and local dependencies."""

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
                github = check_github_release(app_root=self._app_root)
                if github["update_available"] and (
                    not app["update_available"]
                    or parse_version(github["latest_version"]) > parse_version(app["latest_version"])
                ):
                    app.update(github)
                    app["archive_name"] = f'FMPY27-v{github["latest_version"]}.zip'
                elif not app["update_available"]:
                    app["message"] = f'{github["message"]} {app["message"]}'
                dependencies = self._dependency_status()
                update_count = int(app["update_available"]) + int(bool(
                    dependencies.get("exporter", {}).get("update_available")
                ))
                with self._lock:
                    self._snapshot.update({
                        "checked": True, "checked_at": int(time.time()),
                        "has_updates": bool(update_count), "update_count": update_count,
                        "app": app, "dependencies": dependencies, "github_status": github["status"],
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
        threading.Thread(target=self.check_now, daemon=True, name="fm27-update-check").start()

    def manual_install_app_update(self) -> dict[str, Any]:
        if self.status().get("restart_recommended"):
            raise ValueError("Restart FMPY27 before installing another update.")
        selected = self.status()["app"]
        if not selected.get("update_available"):
            selected = self.check_now()["app"]
        if not selected["update_available"]:
            raise ValueError("No newer FMPY27 update is available.")
        version = selected["latest_version"]
        if download_url := selected.get("download_url"):
            with tempfile.TemporaryDirectory(prefix="fmpy27-github-download-") as scratch:
                prepared = None
                if selected.get("installed") and selected.get("source") == "release":
                    try:
                        prepared = _safe_extract_zip(
                            _GitHubZipRanges(download_url), Path(scratch) / "selective", reuse_app_root=self._app_root,
                        )
                        if read_local_app_version(prepared) != version or not (prepared / "logic/ui.py").is_file():
                            prepared = None
                    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile):
                        pass
                if prepared is not None:
                    result = _apply_update_source(prepared, app_root=self._app_root, new_ver=version)
                else:
                    archive = Path(scratch) / selected["archive_name"]
                    candidate = Path(scratch) / "app-only.zip"
                    if selected.get("installed") and (app_update_url := selected.get("app_update_url")):
                        try:
                            _download_github_update(app_update_url, candidate)
                            if _app_update_matches_bundle(candidate, self._app_root, version):
                                archive = candidate
                        except (OSError, ValueError, zipfile.BadZipFile):
                            pass
                    if archive != candidate:
                        _download_github_update(download_url, archive)
                    result = _apply_update_archive(
                        archive, app_root=self._app_root, expected_version=version, app_only=archive == candidate,
                    )
        else:
            archive = update_folder(self._app_root) / selected["archive_name"]
            result = apply_local_update(archive, app_root=self._app_root, expected_version=version)
        with self._lock:
            self._snapshot["restart_recommended"] = True
        return {**result, "updates": self.check_now()}
