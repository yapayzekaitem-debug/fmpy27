# language: Python 3.11+, file: logic/bug_stats.py, target: Zero-bloat event-based open/close statistics tracking and in-app bug reporting
from __future__ import annotations

from collections import deque
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import sys
import threading
import time
import traceback
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import uuid

from updater import read_local_app_version

GITHUB_REPO = "yapayzekaitem-debug/fmpy27"

# Public Cloudflare Worker proxy URL (zero secrets stored in client code).
BUG_STATS_API_BASE = (
    os.environ.get("FMSCOUT_API_BASE", "").strip().rstrip("/")
    or "https://fmpythonscout-api.fmpythonscout.workers.dev"
)
GITHUB_NEW_ISSUE_URL = f"https://github.com/{GITHUB_REPO}/issues/new"

BUG_CATEGORIES: tuple[str, ...] = (
    "Crash / Error",
    "UI / Layout",
    "Scouting & Formulas",
    "Save Loading / Export",
    "Performance",
    "Other",
)

_OPEN_TIMEOUT_S = 3.0
_CLOSE_TIMEOUT_S = 1.1
_BUG_TIMEOUT_S = 12.0

_ERR_LOCK = threading.Lock()
_RECENT_ERRORS: deque[str] = deque(maxlen=15)
_HOOKS_INSTALLED = False

_HOME_PATH_RE = re.compile(
    r"([A-Za-z]:\\Users\\[^\\/\r\n\"']+|/(?:Users|home)/[^/\r\n\"']+)",
    re.IGNORECASE,
)


def _scrub_paths(text: str) -> str:
    s = str(text or "")
    try:
        home = str(Path.home())
        if home and len(home) > 3:
            s = re.sub(re.escape(home), "<USER_HOME>", s, flags=re.IGNORECASE)
            home_fwd = home.replace("\\", "/")
            if home_fwd != home:
                s = re.sub(re.escape(home_fwd), "<USER_HOME>", s, flags=re.IGNORECASE)
    except Exception:
        pass
    return _HOME_PATH_RE.sub("<USER_HOME>", s)


def _user_agent(version: str | None = None) -> str:
    ver = str(version or read_local_app_version() or "1.0.0").strip()
    return f"FMPY27/{ver}"


def _os_tag() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return sys.platform or "unknown"


def _os_display() -> str:
    sys_name = platform.system() or sys.platform
    rel = platform.release() or ""
    mach = platform.machine() or ""
    parts = [p for p in (sys_name, rel) if p]
    base = " ".join(parts) or sys.platform
    return f"{base} ({mach})" if mach else base


def record_error(context: str, exc_or_text: Any) -> None:
    """Append a sanitized error snippet to the tiny in-memory ring buffer (zero disk I/O)."""
    try:
        if isinstance(exc_or_text, BaseException):
            body = "".join(traceback.format_exception(type(exc_or_text), exc_or_text, exc_or_text.__traceback__))
        else:
            body = str(exc_or_text or "")
        body = _scrub_paths(body).strip()
        if not body:
            return
        ts = time.strftime("%H:%M:%S")
        entry = f"[{ts}] {context}: {body}"
        if len(entry) > 3000:
            entry = entry[:2990] + "\n…(truncated)"
        with _ERR_LOCK:
            _RECENT_ERRORS.append(entry)
    except Exception:
        pass


def get_recent_errors_text(max_chars: int = 5800) -> str:
    with _ERR_LOCK:
        items = list(_RECENT_ERRORS)
    if not items:
        return ""
    joined = "\n\n---\n\n".join(items)
    if len(joined) > max_chars:
        joined = "…(older errors trimmed)\n" + joined[-(max_chars - 30):]
    return joined


def install_error_hooks() -> None:
    """Capture uncaught Python/thread exceptions into the in-memory ring buffer without altering default behavior."""
    global _HOOKS_INSTALLED
    with _ERR_LOCK:
        if _HOOKS_INSTALLED:
            return
        _HOOKS_INSTALLED = True

    orig_excepthook = sys.excepthook

    def _sys_hook(exc_type: type[BaseException], exc_val: BaseException, exc_tb: Any) -> None:
        try:
            if not issubclass(exc_type, KeyboardInterrupt):
                tb_txt = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
                record_error("Uncaught", tb_txt)
        except Exception:
            pass
        if orig_excepthook is not None:
            orig_excepthook(exc_type, exc_val, exc_tb)

    sys.excepthook = _sys_hook

    orig_thread_hook = getattr(threading, "excepthook", None)
    if orig_thread_hook is not None:
        def _thread_hook(args: Any) -> None:
            try:
                if args.exc_type is not SystemExit:
                    tb_txt = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
                    tname = getattr(getattr(args, "thread", None), "name", "thread")
                    record_error(f"Thread({tname})", tb_txt)
            except Exception:
                pass
            orig_thread_hook(args)

        threading.excepthook = _thread_hook


def _post_json(path: str, payload: dict[str, Any], *, timeout: float, version: str | None = None) -> tuple[int, dict[str, Any]]:
    url = f"{BUG_STATS_API_BASE}{path}"
    data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": _user_agent(version),
            "X-App": "FMPY27",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                parsed = {"ok": False, "error": f"Server returned non-JSON response (HTTP {int(resp.status)})"}
            return int(resp.status), parsed if isinstance(parsed, dict) else {}
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        finally:
            try:
                exc.close()
            except Exception:
                pass
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except Exception:
            parsed = {"ok": False, "error": raw[:240] or f"HTTP {exc.code}"}
        return int(exc.code), parsed if isinstance(parsed, dict) else {"ok": False, "error": f"HTTP {exc.code}"}


class SessionStatsTracker:
    """Strictly event-based, zero-timer, zero-overhead open/close statistics tracking.

    Fires at most ONE HTTP request on startup (`open`) and ONE HTTP request on shutdown (`close` with
    elapsed seconds). No polling, no background timers, no persistent threads, and never blocks UI.
    """

    def __init__(
        self,
        *,
        install_id: str,
        version: str | None = None,
    ) -> None:
        self.session_id: str = uuid.uuid4().hex
        self.install_id: str = str(install_id or "").strip() or uuid.uuid4().hex
        self.version: str = str(version or read_local_app_version() or "1.0.0").strip()
        self.os_tag: str = _os_tag()
        self._started_mono: float = time.monotonic()
        self._lock = threading.Lock()
        self._open_sent: bool = False
        self._close_sent: bool = False

    def elapsed_seconds(self) -> int:
        return max(0, int(round(time.monotonic() - self._started_mono)))

    def send_open_once(self) -> None:
        with self._lock:
            if self._open_sent:
                return
            self._open_sent = True

        payload = {
            "event": "open",
            "session_id": self.session_id,
            "install_id": self.install_id,
            "version": self.version,
            "os": self.os_tag,
        }

        def _worker() -> None:
            try:
                _post_json("/v1/event", payload, timeout=_OPEN_TIMEOUT_S, version=self.version)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True, name="fmscout-open-stats").start()

    def send_close_once(self, *, wait_s: float = _CLOSE_TIMEOUT_S) -> None:
        with self._lock:
            if self._close_sent:
                return
            self._close_sent = True
            duration_s = self.elapsed_seconds()

        payload = {
            "event": "close",
            "session_id": self.session_id,
            "install_id": self.install_id,
            "version": self.version,
            "os": self.os_tag,
            "duration_s": duration_s,
        }

        def _worker() -> None:
            try:
                _post_json("/v1/event", payload, timeout=max(0.5, wait_s), version=self.version)
            except Exception:
                pass

        t = threading.Thread(target=_worker, daemon=True, name="fmscout-close-stats")
        t.start()
        if wait_s > 0:
            t.join(timeout=wait_s)


def _pkg_version(name: str) -> str:
    try:
        return str(importlib.metadata.version(name))
    except Exception:
        return ""


def collect_diagnostics(
    state: Any,
    status_payload: dict[str, Any] | None = None,
    *,
    zoom_pct: int = 100,
    include_errors: bool = True,
) -> dict[str, Any]:
    """Build a strictly sanitized diagnostics dictionary (zero personal paths, usernames, save names, or club names)."""
    st = status_payload if isinstance(status_payload, dict) else {}
    if not st and state is not None and hasattr(state, "status_payload"):
        try:
            st = state.status_payload()
        except Exception:
            st = {}

    cfg = st.get("config") if isinstance(st.get("config"), dict) else {}
    if not cfg and state is not None and isinstance(getattr(state, "config", None), dict):
        cfg = state.config

    app_ver = read_local_app_version()
    commit = str(cfg.get("installed_commit") or "").strip()[:10]
    pyside_ver = _pkg_version("PySide6-Essentials") or _pkg_version("PySide6")
    fmsave_ver = _pkg_version("fmsave")

    parser_info = st.get("save_parser") if isinstance(st.get("save_parser"), dict) else {}
    if not parser_info and state is not None and hasattr(state, "save_parser_status"):
        try:
            parser_info = state.save_parser_status()
        except Exception:
            parser_info = {}
    eff_parser = str(parser_info.get("effective_mode") or "unknown")
    rust_v = int(parser_info.get("rust_core_version") or 0)
    rust_str = f"{eff_parser} (ABI v{rust_v})" if rust_v > 0 else eff_parser

    sv = st.get("save") if isinstance(st.get("save"), dict) else {}
    dwrs_cfg = cfg.get("dwrs") if isinstance(cfg.get("dwrs"), dict) else {}
    dev_cfg = cfg.get("development") if isinstance(cfg.get("development"), dict) else {}
    ui_cfg = cfg.get("ui") if isinstance(cfg.get("ui"), dict) else {}
    priv_cfg = cfg.get("privacy") if isinstance(cfg.get("privacy"), dict) else {}

    has_export = bool(getattr(state, "active_export", None) is not None)

    diag: dict[str, Any] = {
        "app_version": app_ver,
        "commit": commit,
        "os": _os_display(),
        "python": platform.python_version(),
        "pyside6": pyside_ver,
        "fmsave": fmsave_ver,
        "rust_core": rust_str,
        "save_build": str(sv.get("build") or "none"),
        "save_players": str(sv.get("player_count", 0)) if sv else "0",
        "dwrs_mode": str(dwrs_cfg.get("rating_mode") or "strict"),
        "dev_mode": f"{dev_cfg.get('dev_mode', 'empirical')} (gap_aware={bool(dev_cfg.get('gap_aware', False))})",
        "theme": str(ui_cfg.get("theme") or "oled"),
        "zoom_pct": f"{int(zoom_pct)}%",
        "privacy_masking": str(priv_cfg.get("attribute_masking_mode") or "off"),
        "active_export": "yes" if has_export else "no",
    }
    if include_errors:
        errs = get_recent_errors_text()
        if errs:
            diag["recent_errors"] = errs
    return diag


def format_bug_report_markdown(
    *,
    title: str,
    category: str,
    description: str,
    steps: str = "",
    expected: str = "",
    contact: str = "",
    diagnostics: dict[str, Any] | None = None,
) -> str:
    lines: list[str] = [f"**Category:** `{category}`"]
    if contact.strip():
        lines.append(f"**Contact:** {contact.strip()}")
    lines.extend(["", "### Description", description.strip()])
    if steps.strip():
        lines.extend(["", "### Steps to Reproduce", steps.strip()])
    if expected.strip():
        lines.extend(["", "### Expected Behavior", expected.strip()])
    if diagnostics:
        lines.extend(["", "### System & App Diagnostics (sanitized)"])
        for k, v in diagnostics.items():
            if k == "recent_errors" or v in (None, ""):
                continue
            lines.append(f"- **{k}:** `{v}`")
        errs = str(diagnostics.get("recent_errors") or "").strip()
        if errs:
            lines.extend(["", "### Recent Errors", "```text", errs, "```"])
    return "\n".join(lines).strip()


def build_github_fallback_url(
    *,
    title: str,
    category: str,
    description: str,
    steps: str = "",
    expected: str = "",
    contact: str = "",
    diagnostics: dict[str, Any] | None = None,
) -> str:
    body = format_bug_report_markdown(
        title=title,
        category=category,
        description=description,
        steps=steps,
        expected=expected,
        contact=contact,
        diagnostics=diagnostics,
    )
    if len(body) > 4500:
        body = body[:4480] + "\n…(truncated for URL)"
    qs = urllib.parse.urlencode({
        "title": f"[{category}] {title.strip()}",
        "labels": "bug,in-app-report",
        "body": body,
    })
    return f"{GITHUB_NEW_ISSUE_URL}?{qs}"


def submit_bug_report(
    *,
    title: str,
    category: str,
    description: str,
    steps: str = "",
    expected: str = "",
    contact: str = "",
    diagnostics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Submit a bug report to the Cloudflare Worker proxy, which files a GitHub Issue securely."""
    clean_title = str(title or "").strip()
    clean_desc = str(description or "").strip()
    if len(clean_title) < 4:
        raise ValueError("Please enter a brief bug title (at least 4 characters).")
    if len(clean_desc) < 10:
        raise ValueError("Please describe the bug (at least 10 characters).")

    ver = read_local_app_version()
    payload: dict[str, Any] = {
        "title": clean_title,
        "category": str(category or "Other").strip(),
        "description": clean_desc,
        "steps": str(steps or "").strip(),
        "expected": str(expected or "").strip(),
        "contact": str(contact or "").strip(),
        "version": ver,
        "os": _os_tag(),
        "diagnostics": diagnostics or {},
    }
    try:
        status, data = _post_json("/v1/bug", payload, timeout=_BUG_TIMEOUT_S, version=ver)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach the bug report server (offline or network error: {exc.reason}).") from exc
    except TimeoutError as exc:
        raise RuntimeError("Bug report request timed out. Check your internet connection and try again.") from exc
    except (OSError, json.JSONDecodeError, Exception) as exc:
        raise RuntimeError(f"Could not send bug report ({type(exc).__name__}: {exc}).") from exc

    if status in (200, 201) and data.get("ok"):
        return {
            "ok": True,
            "issue_number": int(data.get("issue_number") or 0),
            "issue_url": str(data.get("issue_url") or ""),
        }
    err_msg = str(data.get("error") or f"Server returned HTTP {status}")
    raise RuntimeError(err_msg)

