"""Local dependency assets shipped with FMPY27."""

from __future__ import annotations

import importlib.metadata
import re
import subprocess
from pathlib import Path


def vitals_root(logic_dir: Path) -> Path:
    """Move the 1.0.19-compatible payload into its installed location."""
    destination = logic_dir / "vitals"
    legacy = logic_dir / "data" / "vitals-bootstrap"
    if legacy.is_dir():
        if (logic_dir.parent / ".git").exists() and not (destination / "fmsave").is_dir():
            return legacy
        if not destination.exists():
            try:
                legacy.replace(destination)
            except OSError:
                pass
        if legacy.is_dir():
            try:
                destination.mkdir(parents=True, exist_ok=True)
            except OSError:
                return legacy
            for entry in legacy.iterdir():
                target = destination / entry.name
                if not target.exists():
                    try:
                        entry.replace(target)
                    except OSError:
                        continue
            if not (destination / "fmsave").is_dir():
                return legacy
    return destination



def _version(value: str) -> tuple[int, ...]:
    match = re.match(r"^([0-9]+(?:\.[0-9]+)*)", value)
    return tuple(map(int, match[1].split("."))) if match else ()


def bundled_fmsave_version(logic_dir: Path) -> str:
    fmsave = vitals_root(logic_dir) / "fmsave"
    versions = []
    for wheel in fmsave.glob("fmsave-*-py3-none-any.whl"):
        version = wheel.name.removeprefix("fmsave-").removesuffix("-py3-none-any.whl")
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
            versions.append(version)
    return max(versions, key=_version, default="")


def check_local_fmsave(logic_dir: Path) -> dict[str, str | bool]:
    try:
        installed = importlib.metadata.version("fmsave")
    except importlib.metadata.PackageNotFoundError:
        installed = ""
    bundled = bundled_fmsave_version(logic_dir)
    return {
        "installed": bool(installed), "installed_version": installed,
        "bundled_version": bundled, "available": bool(bundled),
        "update_available": bool(bundled and installed and _version(bundled) > _version(installed)),
    }


def offline_fmsave_install_command(python: Path, logic_dir: Path) -> list[str]:
    wheels = vitals_root(logic_dir) / "fmsave"
    version = bundled_fmsave_version(logic_dir)
    if version:
        return [
            str(python), "-B", "-m", "pip", "--isolated", "install",
            "--disable-pip-version-check", "--no-index", "--no-cache-dir",
            "--only-binary=:all:", "--find-links", str(wheels), f"fmsave=={version}",
        ]
    import tempfile, urllib.request
    base_url = "https://raw.githubusercontent.com/yapayzekaitem-debug/fmpy27/18aca40/logic/data/vitals-bootstrap/fmsave"
    tmp_dir = Path(tempfile.mkdtemp(prefix="fmpy27-fmsave-"))
    whl = "fmsave-0.18.1-py3-none-any.whl"
    req = urllib.request.Request(f"{base_url}/{whl}", headers={"User-Agent": "FMPY27"})
    with urllib.request.urlopen(req, timeout=60) as r:
        (tmp_dir / whl).write_bytes(r.read())
    return [
        str(python), "-B", "-m", "pip", "--isolated", "install",
        "--disable-pip-version-check", "--no-index", "--no-cache-dir",
        "--only-binary=:all:", "--find-links", str(tmp_dir), "fmsave==0.18.1",
    ]


def install_missing_fmsave(python: Path, logic_dir: Path) -> None:
    cmd = offline_fmsave_install_command(python, logic_dir)
    pip = subprocess.run(
        [str(python), "-B", "-m", "pip", "--version"], capture_output=True,
    )
    if pip.returncode:
        bootstrap = subprocess.run(
            [str(python), "-B", "-m", "ensurepip", "--upgrade"],
            capture_output=True, text=True, errors="replace",
        )
        if bootstrap.returncode:
            raise RuntimeError((bootstrap.stderr or bootstrap.stdout).strip() or "Bundled pip could not be initialized")
    result = subprocess.run(
        cmd,
        capture_output=True, text=True, errors="replace",
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail or "FMSave could not be installed from the bundled wheels")
