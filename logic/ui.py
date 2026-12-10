# language: Python 3.14, file: logic/ui.py, target: Desktop (pywebview) and browser UI server for FM27 analyzer
from __future__ import annotations

import argparse
import atexit
import copy
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import warnings
import zlib
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from array import array
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

import analyze as core_analyze
from dev import _EMPIRICAL_AGE_WEIGHTS, compute_development_from_inputs, is_gk_pos_tuple
from dwrs import (
    ATTR_INDEX,
    ATTR_LIST,
    ATTR_VEC_LEN,
    POS_INDEX,
    POSITION_TO_FMSAVE,
    DwrsEngine,
    decode_pos_mask,
    normalize_custom_curves,
    normalize_custom_role_familiarity,
    normalize_custom_role_mods,
    normalize_custom_role_weights,
    normalize_custom_synergies,
    normalize_custom_weights,
    normalize_pos_familiarity_boost,
    normalize_pos_familiarity_scope,
)
from exporter_io import ExportedFilter, load_export, merge_exports, parse_export_text, player_export_id
from parallel_eval import CancelToken, ParallelEvaluator, PlayerSlab
import rust_bridge
from rust_bridge import HAS_RUST_CORE
import save_importer as _save_importer
from compact_store import CompactPlayerStore
from bug_stats import (
    SessionStatsTracker,
    collect_diagnostics as _collect_bug_diagnostics,
    install_error_hooks as _install_error_hooks,
    record_error as _record_bug_error,
    submit_bug_report as _submit_bug_report,
)
from updater import UpdateManager, update_folder
from vital_assets import check_local_fmsave, install_missing_fmsave


class _LazyFmsaveProxy:
    """Zero-RAM lazy proxy for fmsave (+20.4 MB saved in GUI process until raw .fm parsing is needed)."""

    def __init__(self) -> None:
        self._ver: str | None = None

    @property
    def __version__(self) -> str:
        if self._ver is None:
            mod = sys.modules.get("fmsave")
            if mod is not None:
                self._ver = str(getattr(mod, "__version__", ""))
            else:
                try:
                    import importlib.metadata as _im
                    self._ver = _im.version("fmsave")
                except Exception:
                    self._ver = ""
        return self._ver

    @staticmethod
    def open(path: Any, *args: Any, **kwargs: Any) -> Any:
        import fmsave as _real_fmsave
        core_analyze.patch_fmsave_closing_header()
        return _real_fmsave.open(path, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        import fmsave as _real_fmsave
        core_analyze.patch_fmsave_closing_header()
        return getattr(_real_fmsave, name)


fmsave: Any = _LazyFmsaveProxy()
from setup_helper import (
    DEFAULT_EXPORTS_REL,
    FACE_MIME,
    GUIDE_DIR,
    SLIDES_DIR,
    VIEWS_DIR,
    FacepackResolver,
    auto_install_bepinex,
    check_local_exporter,
    clean_path_text,
    detect_fm_game_dir,
    install_uid_view,
    is_football_manager_running,
    normalize_fm_game_dir,
    open_folder_in_os,
    pick_folder,
    probe_setup_status,
    resolve_app_path,
    resolve_exports_dir,
    resolve_games_dir,
    upgrade_bundled_exporter,
    write_bepinex_cfg,
)

import gc as _gc

LOGIC_DIR = Path(__file__).resolve().parent
UI_DIR = LOGIC_DIR / "ui"
CONFIG_PATH = LOGIC_DIR / "config.json"
# The Reset Defaults button affects the editable formula controls.
FORMULA_DEFAULTS = {
    "dwrs": {
        "rating_mode": "strict",
        "role_share": 0.33,
        "gk_role_share": 0.2,
        "key_factor": 1.5,
        "preferable_factor": 1.2,
        "include_hidden_hg": True,
        "min_position_rating": 15,
        "pos_familiarity_boost": 0.0,
        "pos_familiarity_scope": "both",
        "custom_role_familiarity": {},
        "custom_synergies": [],
        "custom_weights": {},
        "custom_curves": {},
        "custom_role_mods": {},
        "custom_role_weights": {},
    },
    "development": {
        "dev_mode": "empirical",
        "gap_aware": False,
        "prof_weight": 0.5,
        "amb_weight": 0.25,
        "det_weight": 0.25,
        "work_rate_weight": 0.0,
        "natural_fitness_bonus": 0.06,
        "injury_proneness_penalty": 0.0,
        "gk_age_shift": 2.5,
        "annual_ca_scale": 15.0,
        "age_factors": {str(a): float(w) for a, w in _EMPIRICAL_AGE_WEIGHTS if a <= 28},
        "post_peak_age_factor": 0.01,
    },
}
UI_THEME_DEFAULTS = {
    "theme": "oled",
    "accent": "",
    "density": "comfortable",
    "high_contrast": False,
    "height_unit": "cm",
}
ALL_HIDDEN_ATTR_KEYS: tuple[str, ...] = (
    "prof", "amb", "pres", "cons", "imp_m", "inj",
    "loyalty", "adaptability", "sportsmanship", "temperament",
    "controversy", "versatility", "dirtiness",
)
_HIDDEN_ATTR_KEY_TO_NAME: dict[str, str] = {
    "prof": "Professionalism",
    "amb": "Ambition",
    "pres": "Pressure",
    "cons": "Consistency",
    "imp_m": "Important Matches",
    "inj": "Injury Proneness",
    "loyalty": "Loyalty",
    "adaptability": "Adaptability",
    "sportsmanship": "Sportsmanship",
    "temperament": "Temperament",
    "controversy": "Controversy",
    "versatility": "Versatility",
    "dirtiness": "Dirtiness",
}
_REPUTATION_KEYS: tuple[str, ...] = ("rep_current", "rep_home", "rep_world", "rep_bucket", "club_reputation")
_EXPORT_ATTR_ALIASES: dict[str, tuple[str, ...]] = {
    "Corners": ("corners", "cor"),
    "Crossing": ("crossing", "cro"),
    "Dribbling": ("dribbling", "dri"),
    "Finishing": ("finishing", "fin"),
    "First Touch": ("first touch", "fir", "1st"),
    "Free Kick Taking": ("free kick taking", "fre", "fk"),
    "Heading": ("heading", "hea"),
    "Long Shots": ("long shots", "lon", "lngsh"),
    "Long Throws": ("long throws", "l th", "lth", "lngth"),
    "Marking": ("marking", "mar"),
    "Passing": ("passing", "pas"),
    "Penalty Taking": ("penalty taking", "pen"),
    "Tackling": ("tackling", "tck"),
    "Technique": ("technique", "tec"),
    "Aggression": ("aggression", "agg"),
    "Anticipation": ("anticipation", "ant"),
    "Bravery": ("bravery", "bra"),
    "Composure": ("composure", "cmp"),
    "Concentration": ("concentration", "cnt"),
    "Decisions": ("decisions", "dec"),
    "Determination": ("determination", "det"),
    "Flair": ("flair", "fla"),
    "Leadership": ("leadership", "ldr"),
    "Off the Ball": ("off the ball", "otb"),
    "Positioning": ("positioning", "pos"),
    "Teamwork": ("teamwork", "tea"),
    "Vision": ("vision", "vis"),
    "Work Rate": ("work rate", "wor"),
    "Acceleration": ("acceleration", "acc"),
    "Agility": ("agility", "agi"),
    "Balance": ("balance", "bal"),
    "Jumping Reach": ("jumping reach", "jum", "jmp"),
    "Natural Fitness": ("natural fitness", "nat", "natfit"),
    "Pace": ("pace", "pac"),
    "Stamina": ("stamina", "sta"),
    "Strength": ("strength", "str"),
    "Aerial Reach": ("aerial reach", "aer"),
    "Command of Area": ("command of area", "cmd"),
    "Communication": ("communication", "com", "comm"),
    "Eccentricity": ("eccentricity", "ecc"),
    "Handling": ("handling", "han"),
    "Kicking": ("kicking", "kic"),
    "One vs One": ("one vs one", "one on ones", "1v1"),
    "Punching": ("punching", "punching (tendency)", "pun"),
    "Reflexes": ("reflexes", "ref"),
    "Rushing Out (Tendency)": ("rushing out (tendency)", "rushing out", "tro", "rush"),
    "Throwing": ("throwing", "thr"),
}
PRIVACY_DEFAULTS: dict[str, Any] = {
    "hide_ca": False,
    "hide_pa": False,
    "hide_gap": False,
    "hide_dev_pct": False,
    "hide_proj_ca": False,
    "hide_reputation": False,
    "hide_hidden_attrs": [],
    "exclude_hidden_from_ratings": False,
    "attribute_masking_mode": "off",
    "mask_style": "range_tight",
    "mask_band_span": 4,
    "mask_allow_own_club": True,
    "mask_hide_unscouted_ratings": False,
}


def _normalize_privacy_config(raw: Any) -> dict[str, Any]:
    out = copy.deepcopy(PRIVACY_DEFAULTS)
    if not isinstance(raw, dict):
        return out
    for bkey in (
        "hide_ca", "hide_pa", "hide_gap", "hide_dev_pct", "hide_proj_ca",
        "hide_reputation", "exclude_hidden_from_ratings",
        "mask_allow_own_club", "mask_hide_unscouted_ratings",
    ):
        if bkey in raw:
            out[bkey] = bool(raw[bkey])
    mode = str(raw.get("attribute_masking_mode") or "off").strip().lower()
    out["attribute_masking_mode"] = mode if mode in ("off", "export_only", "band_ranges") else "off"
    style = str(raw.get("mask_style") or "range_tight").strip().lower()
    valid_styles = ("range_tight", "range_4", "range_wide", "range_6", "range_custom", "hidden")
    out["mask_style"] = style if style in valid_styles else "range_tight"
    try:
        span_raw = int(raw.get("mask_band_span", 4))
    except (TypeError, ValueError):
        span_raw = 4
    out["mask_band_span"] = max(1, min(19, span_raw))
    raw_ha = raw.get("hide_hidden_attrs")
    if isinstance(raw_ha, (list, tuple, set)):
        valid = set(ALL_HIDDEN_ATTR_KEYS)
        out["hide_hidden_attrs"] = [k for k in ALL_HIDDEN_ATTR_KEYS if k in {str(x).strip() for x in raw_ha} and k in valid]
    return out


def _privacy_hidden_keys(privacy: dict[str, Any]) -> set[str]:
    hidden: set[str] = set()
    if privacy.get("hide_ca"):
        hidden.add("ca")
    if privacy.get("hide_pa"):
        hidden.add("pa")
    if privacy.get("hide_gap"):
        hidden.add("gap")
    if privacy.get("hide_dev_pct"):
        hidden.update(("dev_pct", "ga_dev_pct"))
    if privacy.get("hide_proj_ca"):
        hidden.add("proj_ca")
    if privacy.get("hide_reputation"):
        hidden.update(_REPUTATION_KEYS)
    for k in privacy.get("hide_hidden_attrs", ()):
        if k in _HIDDEN_ATTR_KEY_TO_NAME:
            hidden.add(k)
    return hidden


def _is_player_masked(
    club_uid: int | None,
    loan_parent_uid: int | None,
    managed_uid: int | None,
    privacy: dict[str, Any],
) -> bool:
    if privacy.get("attribute_masking_mode", "off") == "off":
        return False
    if privacy.get("mask_allow_own_club", True) and managed_uid is not None:
        if club_uid == managed_uid or loan_parent_uid == managed_uid:
            return False
    return True


def _lookup_export_attr(export_row: dict[str, str] | None, attr_name: str) -> str | None:
    if not export_row:
        return None
    aliases = _EXPORT_ATTR_ALIASES.get(attr_name) or (attr_name.lower(),)
    lower_map = {k.strip().lower(): v for k, v in export_row.items()}
    for alias in aliases:
        val = lower_map.get(alias)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    return None


def _mask_attr_value(
    uid: int,
    attr_name: str,
    true_val: Any,
    privacy: dict[str, Any],
    export_row: dict[str, str] | None,
) -> str:
    if privacy.get("attribute_masking_mode") == "export_only":
        exp_val = _lookup_export_attr(export_row, attr_name)
        if exp_val is not None:
            return exp_val
    style = privacy.get("mask_style", "range_tight")
    if style == "hidden":
        return "—"
    try:
        v = max(1, min(20, int(true_val)))
    except (TypeError, ValueError):
        return "—"
    if style == "range_tight":
        span = 3
    elif style == "range_4":
        span = 4
    elif style == "range_wide":
        span = 5
    elif style == "range_6":
        span = 6
    elif style == "range_custom":
        try:
            span = max(1, min(19, int(privacy.get("mask_band_span", 4))))
        except (TypeError, ValueError):
            span = 4
    else:
        span = 3
    digest = hashlib.blake2b(f"{uid}:{attr_name}".encode("utf-8"), digest_size=2).digest()
    off = int.from_bytes(digest, "little") % (span + 1)
    lo = max(1, min(20 - span, v - off))
    hi = min(20, lo + span)
    if v < lo:
        lo = v
    elif v > hi:
        hi = v
    return f"{lo}-{hi}"


def _apply_privacy_to_row(
    row: dict[str, Any],
    *,
    club_uid: int | None,
    loan_parent_uid: int | None,
    managed_uid: int | None,
    privacy: dict[str, Any],
    export_row: dict[str, str] | None,
) -> dict[str, Any]:
    hidden_keys = _privacy_hidden_keys(privacy)
    for k in hidden_keys:
        if k in row:
            row[k] = None
    hidden_attr_names = {_HIDDEN_ATTR_KEY_TO_NAME[k] for k in privacy.get("hide_hidden_attrs", ()) if k in _HIDDEN_ATTR_KEY_TO_NAME}
    attrs = row.get("attrs")
    if isinstance(attrs, dict) and hidden_attr_names:
        for aname in hidden_attr_names:
            attrs.pop(aname, None)

    masked = _is_player_masked(club_uid, loan_parent_uid, managed_uid, privacy)
    row["is_masked"] = masked
    if masked:
        uid = int(row.get("uid") or 0)
        if isinstance(attrs, dict):
            for aname, aval in list(attrs.items()):
                if aname in hidden_attr_names:
                    continue
                attrs[aname] = _mask_attr_value(uid, aname, aval, privacy, export_row)
        for short_k, full_n in (
            ("pace", "Pace"),
            ("acc", "Acceleration"),
            ("sta", "Stamina"),
            ("jmp", "Jumping Reach"),
            ("det", "Determination"),
            ("work_rate", "Work Rate"),
            ("nat_fit", "Natural Fitness"),
            ("cons", "Consistency"),
            ("imp_m", "Important Matches"),
            ("pres", "Pressure"),
            ("left_foot", "Left Foot"),
            ("right_foot", "Right Foot"),
        ):
            if short_k in row and row[short_k] is not None and short_k not in hidden_keys:
                row[short_k] = _mask_attr_value(uid, full_n, row[short_k], privacy, export_row)
        if privacy.get("mask_hide_unscouted_ratings"):
            row["ratings_masked"] = True
            for rk in ("best_ip_score", "best_oop_score", "pure_ip_score", "pure_oop_score", "target_score"):
                if rk in row:
                    row[rk] = None
            for rk in ("best_ip_role", "best_oop_role", "pure_ip_role", "pure_oop_role"):
                if rk in row:
                    row[rk] = ""
            if "role_scores" in row:
                row["role_scores"] = {}
            if "all_scores" in row:
                row["all_scores"] = {}
            if "strict_scores" in row:
                row["strict_scores"] = {}
    return row
DEFAULT_AGE_FACTORS = {
    "15": 1, "16": 1, "17": 1, "18": 1, "19": 0.95, "20": 0.88,
    "21": 0.78, "22": 0.66, "23": 0.52, "24": 0.38, "25": 0.25,
    "26": 0.14, "27": 0.07, "28": 0.03,
}
_ROLE_CACHE_MAX = 3
_PARALLEL_GROUP_THRESHOLD = 128 if HAS_RUST_CORE else 2000
_PARALLEL_ROLE_THRESHOLD = 256 if HAS_RUST_CORE else 2500
VIEW_KEYS = (
    "visible", "widths", "col_widths", "fitMode", "width_mode", "freeze", "freeze_first",
    "zoom", "main_scroll_speed", "drawer_scroll_speed", "currency",
    "sortKey", "sortKeys", "sort_bys", "sortDir", "sortDirs", "sort_dirs",
    "col_filters", "adv_filters", "qf_fields", "query", "simplify_roles", "target_roles",
)
_SESSION_CHOICE_KEYS = frozenset({
    "save", "save_path", "save_name",
    "export", "exports", "export_path", "export_paths",
    "active_export", "active_export_paths", "use_export",
})
PROFILES_DIR = LOGIC_DIR / "profiles"
PROFILES_DIR.mkdir(parents=True, exist_ok=True)
QUICK_FILTERS_DIR = LOGIC_DIR / "quick_filters"
QUICK_FILTERS_DIR.mkdir(parents=True, exist_ok=True)
EXPORTS_DIR = LOGIC_DIR.parent / "exports"
EXPORTED_WEIGHINGS_DIR = EXPORTS_DIR / "weighings"
EXPORTED_SAVES_DIR = EXPORTS_DIR / "saves"
EXPORTED_SHORTLISTS_DIR = EXPORTS_DIR / "shortlists"
EXPORTED_PLAYERS_DIR = EXPORTS_DIR / "players"
EXPORTED_CLUBS_DIR = EXPORTS_DIR / "clubs"
EXPORTED_STATS_DIR = EXPORTS_DIR / "statistics"
_LEGACY_EXPORTED_SAVES_DIR = LOGIC_DIR.parent / "exported_saves"


def ensure_export_subdir(category: str) -> Path:
    """Return and create a categorized export folder directly under FMPY27/exports/<category>/."""
    cat_map = {
        "saves": EXPORTED_SAVES_DIR,
        "weighings": EXPORTED_WEIGHINGS_DIR,
        "shortlists": EXPORTED_SHORTLISTS_DIR,
        "players": EXPORTED_PLAYERS_DIR,
        "clubs": EXPORTED_CLUBS_DIR,
        "statistics": EXPORTED_STATS_DIR,
    }
    key = str(category or "").strip().lower()
    target = cat_map.get(key)
    if target is None:
        safe = "".join(ch for ch in key if ch.isalnum() or ch in ("_", "-")) or "misc"
        target = EXPORTS_DIR / safe
    target.mkdir(parents=True, exist_ok=True)
    return target
FLAGS_PATH = LOGIC_DIR / "data" / "flags.json"
_FLAGS_LOCK = threading.Lock()
_FLAGS_BYTES: dict[str, bytes] | None = None
SAVE_DB_PATH = LOGIC_DIR / "save.db"
_PACK_DEV_14H = struct.Struct("<14h").pack


_EXTRA_FLAG_SVGS: dict[str, bytes] = {
    "ES-PV": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">'
        '<rect width="640" height="480" fill="#d52b1e"/>'
        '<path d="M0 0L640 480M640 0L0 480" stroke="#009b48" stroke-width="88"/>'
        '<path d="M320 0v480M0 240h640" stroke="#ffffff" stroke-width="88"/>'
        '</svg>'
    ).encode("utf-8"),
    "MC": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">'
        '<rect width="640" height="240" fill="#ce1126"/>'
        '<rect y="240" width="640" height="240" fill="#ffffff"/>'
        '</svg>'
    ).encode("utf-8"),
    "TZ-ZN": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">'
        '<rect width="640" height="160" fill="#00a3dd"/>'
        '<rect y="160" width="640" height="160" fill="#000000"/>'
        '<rect y="320" width="640" height="160" fill="#1eb53a"/>'
        '<rect width="220" height="160" fill="#1eb53a"/>'
        '<polygon points="0,160 220,0 220,160" fill="#00a3dd"/>'
        '<path d="M0 160L220 0" stroke="#fcd116" stroke-width="34"/>'
        '<path d="M0 160L220 0" stroke="#000000" stroke-width="20"/>'
        '</svg>'
    ).encode("utf-8"),
    "VN": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">'
        '<rect width="640" height="480" fill="#da251d"/>'
        '<polygon points="320,96 355,204 468,204 377,270 412,378 320,312 228,378 263,270 172,204 285,204" fill="#ffff00"/>'
        '</svg>'
    ).encode("utf-8"),
    "NI": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">'
        '<rect width="640" height="160" fill="#0067c6"/>'
        '<rect y="160" width="640" height="160" fill="#ffffff"/>'
        '<rect y="320" width="640" height="160" fill="#0067c6"/>'
        '<polygon points="320,185 370,285 270,285" fill="#9cd2f5" stroke="#d4af37" stroke-width="10"/>'
        '</svg>'
    ).encode("utf-8"),
    "RE": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">'
        '<rect width="640" height="480" fill="#0055a4"/>'
        '<polygon points="0,480 320,240 640,480" fill="#ef4135"/>'
        '<polygon points="320,240 0,210 0,270" fill="#ffd700"/>'
        '<polygon points="320,240 640,210 640,270" fill="#ffd700"/>'
        '<polygon points="320,240 0,0 70,0" fill="#ffd700"/>'
        '<polygon points="320,240 640,0 570,0" fill="#ffd700"/>'
        '<polygon points="320,240 295,0 345,0" fill="#ffd700"/>'
        '</svg>'
    ).encode("utf-8"),
    "YT": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">'
        '<rect width="213.3" height="480" fill="#0055a4"/>'
        '<rect x="213.3" width="213.4" height="480" fill="#ffffff"/>'
        '<rect x="426.7" width="213.3" height="480" fill="#ef4135"/>'
        '</svg>'
    ).encode("utf-8"),
}


def _get_flag_svg_bytes(code: str) -> bytes:
    """Lazy-load flag SVGs as pre-encoded UTF-8 bytes on first /flag/ request (saves ~4 MB startup RAM)."""
    if code in _EXTRA_FLAG_SVGS:
        return _EXTRA_FLAG_SVGS[code]
    global _FLAGS_BYTES
    cache = _FLAGS_BYTES
    if cache is None:
        with _FLAGS_LOCK:
            cache = _FLAGS_BYTES
            if cache is None:
                raw = json.loads(FLAGS_PATH.read_text(encoding="utf-8")) if FLAGS_PATH.is_file() else {}
                cache = {str(k): str(v).encode("utf-8") for k, v in raw.items()}
                cache.update(_EXTRA_FLAG_SVGS)
                _FLAGS_BYTES = cache
    return cache.get(code) or cache.get("XX", b"")


import save_importer  # noqa: E402
from save_importer import (  # noqa: E402
    _COLUMN_GROUP,
    _EMPTY_SUMMARY,
    _GROUP_COLUMNS,
    _SAVE_DB_INDEXES,
    _SAVE_DB_INSERT_COLS,
    _SAVE_DB_INSERT_PH,
    _SAVE_DB_SCHEMA,
    _SAVE_DB_VERSION,
    _SUMMARY_COLS,
    _cache_signatures,
    _extract_release_clause,
    _player_db_rows_py as _player_db_rows,
    _rating_keys,
    _season_stats_py as _season_stats,
    _summary_values,
)


_WIN_TRIM_INIT = False
_WIN_GET_HEAPS: Any = None
_WIN_HEAP_COMPACT: Any = None
_WIN_EMPTY_WS: Any = None
_WIN_SET_WS: Any = None
_WIN_GET_PROC: Any = None
_WIN_NEG1: int = 0
_WIN_HANDLE_ARRAY_T: Any = None
_WIN_TRIM_LOCK = threading.Lock()


def _init_win_trim() -> None:
    global _WIN_TRIM_INIT, _WIN_GET_HEAPS, _WIN_HEAP_COMPACT
    global _WIN_EMPTY_WS, _WIN_SET_WS, _WIN_GET_PROC, _WIN_NEG1, _WIN_HANDLE_ARRAY_T
    if _WIN_TRIM_INIT:
        return
    with _WIN_TRIM_LOCK:
        if _WIN_TRIM_INIT:
            return
        if os.name != "nt":
            _WIN_TRIM_INIT = True
            return
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            k32.GetProcessHeaps.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
            k32.GetProcessHeaps.restype = wintypes.DWORD
            k32.HeapCompact.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.HeapCompact.restype = ctypes.c_size_t
            k32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
            k32.SetProcessWorkingSetSize.restype = wintypes.BOOL
            empty_ws = getattr(k32, "K32EmptyWorkingSet", None)
            if empty_ws is not None:
                empty_ws.argtypes = [wintypes.HANDLE]
                empty_ws.restype = wintypes.BOOL
            _WIN_GET_PROC = k32.GetCurrentProcess
            _WIN_GET_HEAPS = k32.GetProcessHeaps
            _WIN_HEAP_COMPACT = k32.HeapCompact
            _WIN_EMPTY_WS = empty_ws
            _WIN_SET_WS = k32.SetProcessWorkingSetSize
            _WIN_NEG1 = ctypes.c_size_t(-1).value
            _WIN_HANDLE_ARRAY_T = wintypes.HANDLE * 64
        except Exception:
            pass
        _WIN_TRIM_INIT = True


def _trim_working_set() -> None:
    """Compact all process heaps and flush pageable working-set pages cleanly on Windows."""
    _gc.collect()
    _gc.collect()
    if os.name != "nt":
        return
    _init_win_trim()
    if _WIN_GET_PROC is None:
        return
    try:
        if _WIN_GET_HEAPS is not None and _WIN_HEAP_COMPACT is not None and _WIN_HANDLE_ARRAY_T is not None:
            heap_buf = _WIN_HANDLE_ARRAY_T()
            n = int(_WIN_GET_HEAPS(len(heap_buf), heap_buf))
            for i in range(min(n, len(heap_buf))):
                h = heap_buf[i]
                if h:
                    _WIN_HEAP_COMPACT(h, 0)
        proc = _WIN_GET_PROC()
        if _WIN_EMPTY_WS is not None and _WIN_EMPTY_WS(proc):
            return
        if _WIN_SET_WS is not None:
            _WIN_SET_WS(proc, _WIN_NEG1, _WIN_NEG1)
    except Exception:
        pass


def _source_key(path: Path) -> str:
    return save_importer.source_key(path, fmsave)


_STRICT_CANONICAL_ROLES: tuple[tuple[str, str], ...] = (
    ("GK-IP", "GK"),
    ("CB-IP", "CB"),
    ("FB-IP", "FB/WB"),
    ("DM-IP", "DM"),
    ("CM-IP", "CM"),
    ("WM", "WM"),
    ("W-IP", "WM/W"),
    ("AM-IP", "CM/AM"),
    ("AM-OOP", "AM/W"),
    ("CFD-IP", "ST"),
)
_STAT_COLUMNS = {"caps", "apps", "goals", "assists", "avg_rating"}


def _prepare_groups(conn, groups, config, meta):
    if not groups:
        return
    signatures = _cache_signatures(config)
    for group in groups:
        key = "lazy_" + group
        expected = signatures[key]
        if meta.get(key) == expected:
            continue
        # Existing, eagerly computed snapshots can reuse their original columns.
        legacy_current = (meta.get("dev_key") == expected if group == "development" else
                          meta.get("dwrs_key") == signatures["lazy_best_ip"])
        if key in meta or not legacy_current:
            cols = _GROUP_COLUMNS[group]
            assignments = ", ".join(f"{c}=NULL" for c in cols)
            conn.execute(f"UPDATE players SET {assignments} WHERE {cols[0]} IS NOT NULL")
        conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, expected))


def _missing_values(row, groups, engine, config, evaluated=None):
    missing = {g for g in groups if row[_GROUP_COLUMNS[g][0]] is None}
    if not missing:
        return {}
    values = {}
    if "development" in missing:
        missing.remove("development")
        if row["age"] is not None:
            dev = compute_development_from_inputs(
                struct.unpack("<14h", row["dev_inputs"]),
                config["development"],
                is_gk=is_gk_pos_tuple(row["pos_tuple"]),
            )
            values.update(dev_pct=dev.dev_probability, ga_dev_pct=dev.ga_dev_probability, proj_ca=dev.projected_ca)
    need_position = "position" in missing
    missing.discard("position")
    min_rating = int(config["dwrs"].get("min_position_rating", 15))
    if missing:
        ev = evaluated or engine.evaluate_player_vec(row["attr_vec"], row["pos_tuple"], min_rating,
                                        include_all_roles=False, summaries=missing)
        summary = dict(zip(_SUMMARY_COLS, _summary_values(ev)))
        for group in sorted(missing):
            for col in _GROUP_COLUMNS[group]:
                values[col] = summary[col]
        if need_position:
            values.update(positions=summary["positions"], is_gk=summary["is_gk"])
    elif need_position:
        positions, gk, outfield = engine.position_info(row["pos_tuple"], min_rating)
        values.update(positions=", ".join(positions), is_gk=int(gk and not outfield))
    return values


def _queue_values(pending, row, values):
    if values:
        pending.setdefault(tuple(values), []).append((*values.values(), row["row_id"]))


def _write_values(conn, pending):
    for cols, rows in pending.items():
        assignments = ", ".join(f"{c}=?" for c in cols)
        conn.executemany(f"UPDATE players SET {assignments} WHERE row_id=?", rows)


def _configure_sqlite_conn(conn: sqlite3.Connection) -> None:
    """Tune transient SQLite connections cleanly: 16 MiB page cache for fast indexed scans."""
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -16384")
    conn.execute("PRAGMA synchronous = NORMAL")


def _fill_candidate_groups(
    conn,
    groups,
    parts,
    bind,
    engine,
    config,
    parallel: ParallelEvaluator | None = None,
    slab_loader: Callable[[], PlayerSlab | None] | None = None,
    cancel: CancelToken | None = None,
):
    """Fill uncached candidates needed to filter or rank before LIMIT (zero-copy parallel ONLY when batch >= threshold)."""
    if not groups:
        return
    missing = " OR ".join(
        "(age IS NOT NULL AND dev_pct IS NULL)" if g == "development" else _GROUP_COLUMNS[g][0] + " IS NULL"
        for g in sorted(groups)
    )
    conditions = " AND ".join([*parts, "(" + missing + ")", "row_id > ?"])
    can_parallel_slab = slab_loader is not None and parallel is not None and ParallelEvaluator.spawn_supported()

    if can_parallel_slab and slab_loader is not None and parallel is not None:
        # Check cheap missing row_id list FIRST — skip slab load completely for small pools (e.g. My Club)!
        sql_ids = f"SELECT row_id FROM players WHERE {conditions} ORDER BY row_id"
        id_rows = conn.execute(sql_ids, (*bind, 0)).fetchall()
        if not id_rows:
            return
        if cancel is not None and cancel.cancelled:
            raise InterruptedError("Query cancelled")
        if len(id_rows) >= _PARALLEL_GROUP_THRESHOLD:
            slab = slab_loader()
            if slab is not None:
                idx_arr = array("I")
                rids_list: list[int] = []
                r2i = slab.row_id_to_index
                for r in id_rows:
                    rid = int(r[0])
                    si = r2i(rid)
                    if si >= 0:
                        idx_arr.append(si)
                        rids_list.append(rid)
                if idx_arr:
                    min_rating = int(config["dwrs"].get("min_position_rating", 15))
                    dev_arr, pos_arr, sum_arr = parallel.compute_slab_groups(
                        slab, idx_arr, engine, config["development"], groups, min_rating, cancel=cancel
                    )
                    if cancel is not None and cancel.cancelled:
                        raise InterruptedError("Query cancelled")
                    valid_roles = engine.valid_roles
                    n_roles = len(valid_roles)
                    need_dev = "development" in groups
                    need_pos = "position" in groups
                    need_bip = "best_ip" in groups
                    need_boop = "best_oop" in groups
                    need_pip = "pure_ip" in groups
                    need_poop = "pure_oop" in groups
                    age_known = slab.age_known

                    non_dev_cols: list[str] = []
                    if need_pos:
                        non_dev_cols.extend(("positions", "is_gk"))
                    if need_bip:
                        non_dev_cols.extend(("best_ip_role", "best_ip_score"))
                    if need_boop:
                        non_dev_cols.extend(("best_oop_role", "best_oop_score"))
                    if need_pip:
                        non_dev_cols.extend(("pure_ip_role", "pure_ip_score"))
                    if need_poop:
                        non_dev_cols.extend(("pure_oop_role", "pure_oop_score"))

                    full_cols = (["dev_pct", "ga_dev_pct", "proj_ca"] + non_dev_cols) if need_dev else non_dev_cols
                    rows_with_dev: list[tuple[Any, ...]] = []
                    rows_no_dev: list[tuple[Any, ...]] = []

                    for k, rid in enumerate(rids_list):
                        si = idx_arr[k]
                        nd_vals: list[Any] = []
                        if need_pos and pos_arr is not None:
                            j2 = k * 2
                            nd_vals.append(decode_pos_mask(pos_arr[j2]))
                            nd_vals.append(int(pos_arr[j2 + 1]))
                        if sum_arr is not None:
                            j8 = k * 8
                            if need_bip:
                                ri = sum_arr[j8]
                                nd_vals.append(valid_roles[ri] if ri < n_roles else "")
                                nd_vals.append(round(sum_arr[j8 + 1] * 0.1, 1) if ri < n_roles else 0.0)
                            if need_boop:
                                ri = sum_arr[j8 + 2]
                                nd_vals.append(valid_roles[ri] if ri < n_roles else "")
                                nd_vals.append(round(sum_arr[j8 + 3] * 0.1, 1) if ri < n_roles else 0.0)
                            if need_pip:
                                ri = sum_arr[j8 + 4]
                                nd_vals.append(valid_roles[ri] if ri < n_roles else "")
                                nd_vals.append(round(sum_arr[j8 + 5] * 0.1, 1) if ri < n_roles else 0.0)
                            if need_poop:
                                ri = sum_arr[j8 + 6]
                                nd_vals.append(valid_roles[ri] if ri < n_roles else "")
                                nd_vals.append(round(sum_arr[j8 + 7] * 0.1, 1) if ri < n_roles else 0.0)
                        if need_dev and dev_arr is not None and age_known[si]:
                            j3 = k * 3
                            dp = dev_arr[j3]
                            if dp >= 0.0:
                                rows_with_dev.append((dp, dev_arr[j3 + 1], dev_arr[j3 + 2], *nd_vals, rid))
                                continue
                        if non_dev_cols:
                            rows_no_dev.append((*nd_vals, rid))

                    if rows_with_dev:
                        asgn = ", ".join(f"{c}=?" for c in full_cols)
                        conn.executemany(f"UPDATE players SET {asgn} WHERE row_id=?", rows_with_dev)
                    if rows_no_dev:
                        asgn = ", ".join(f"{c}=?" for c in non_dev_cols)
                        conn.executemany(f"UPDATE players SET {asgn} WHERE row_id=?", rows_no_dev)
                    return

    cols = ["row_id", "age", "attr_vec", "pos_tuple", "dev_inputs", *(_GROUP_COLUMNS[g][0] for g in sorted(groups))]
    sql = f"SELECT {', '.join(cols)} FROM players WHERE {conditions} ORDER BY row_id LIMIT 2048"
    last_id = 0
    while batch := conn.execute(sql, (*bind, last_id)).fetchall():
        if cancel is not None and cancel.cancelled:
            raise InterruptedError("Query cancelled")
        pending: dict[tuple[str, ...], list[tuple[Any, ...]]] = {}
        for row in batch:
            _queue_values(pending, row, _missing_values(row, groups, engine, config))
        _write_values(conn, pending)
        last_id = batch[-1]["row_id"]


def _write_save_db(rows: Iterable[tuple], meta: dict[str, Any], path: Path) -> None:
    save_importer._write_save_db(rows, meta, path, SAVE_DB_PATH, fmsave)


class _ExportDirWatcher:
    """Zero-CPU Windows directory watcher (FindFirstChangeNotificationW) with lightweight POSIX fallback."""

    def __init__(self, dirs: list[Path], on_change: Any) -> None:
        self._dirs = [d for d in dirs if d.is_dir()]
        self._on_change = on_change
        self._stop_lock = threading.Lock()
        self._stop_handle: Any = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._k32: Any = None

    def start(self) -> None:
        if not self._dirs or self._thread is not None:
            return
        if os.name != "nt":
            def _poll_loop() -> None:
                while not self._stop_event.wait(1.5):
                    try:
                        self._on_change()
                    except Exception:
                        pass

            self._thread = threading.Thread(target=_poll_loop, daemon=True, name="fm27-exp-poll")
            self._thread.start()
            return
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
            k32.CreateEventW.restype = wintypes.HANDLE
            k32.SetEvent.argtypes = (wintypes.HANDLE,)
            k32.SetEvent.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = (wintypes.HANDLE,)
            k32.CloseHandle.restype = wintypes.BOOL
            k32.FindFirstChangeNotificationW.argtypes = (wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD)
            k32.FindFirstChangeNotificationW.restype = wintypes.HANDLE
            k32.FindNextChangeNotification.argtypes = (wintypes.HANDLE,)
            k32.FindNextChangeNotification.restype = wintypes.BOOL
            k32.FindCloseChangeNotification.argtypes = (wintypes.HANDLE,)
            k32.FindCloseChangeNotification.restype = wintypes.BOOL
            k32.WaitForMultipleObjects.argtypes = (
                wintypes.DWORD,
                ctypes.POINTER(wintypes.HANDLE),
                wintypes.BOOL,
                wintypes.DWORD,
            )
            k32.WaitForMultipleObjects.restype = wintypes.DWORD
            k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            k32.WaitForSingleObject.restype = wintypes.DWORD

            invalid = ctypes.c_void_p(-1).value
            stop_h = k32.CreateEventW(None, True, False, None)
            if not stop_h or ctypes.c_void_p(stop_h).value == invalid:
                return

            watch_handles: list[Any] = []
            notify_mask = 0x01 | 0x08 | 0x10  # FILE_NAME | SIZE | LAST_WRITE
            for d in self._dirs:
                wh = k32.FindFirstChangeNotificationW(str(d), False, notify_mask)
                if wh and ctypes.c_void_p(wh).value != invalid:
                    watch_handles.append(wh)

            if not watch_handles:
                k32.CloseHandle(stop_h)
                return

            with self._stop_lock:
                self._k32 = k32
                self._stop_handle = stop_h
            handles = [stop_h, *watch_handles]
            arr_t = wintypes.HANDLE * len(handles)
            h_arr = arr_t(*handles)

            def _loop() -> None:
                try:
                    while True:
                        res = k32.WaitForMultipleObjects(len(handles), h_arr, False, 0xFFFFFFFF)
                        if res == 0 or res == 0xFFFFFFFF:
                            break
                        if 1 <= res < len(handles):
                            k32.FindNextChangeNotification(handles[res])
                            try:
                                self._on_change()
                            except Exception:
                                pass
                finally:
                    for wh in watch_handles:
                        try:
                            k32.FindCloseChangeNotification(wh)
                        except Exception:
                            pass
                    with self._stop_lock:
                        sh = self._stop_handle
                        self._stop_handle = None
                    if sh is not None:
                        try:
                            k32.CloseHandle(sh)
                        except Exception:
                            pass

            self._thread = threading.Thread(target=_loop, daemon=True, name="fm27-exp-watch")
            self._thread.start()
        except Exception:
            return

    def stop(self) -> None:
        self._stop_event.set()
        with self._stop_lock:
            k32 = self._k32
            sh = self._stop_handle
            if k32 is not None and sh is not None:
                try:
                    k32.SetEvent(sh)
                except Exception:
                    pass


def _DaemonThreadingServer(addr: tuple[str, int], handler_cls: Any) -> Any:
    from http.server import ThreadingHTTPServer

    class _LazyDaemonHTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return _LazyDaemonHTTPServer(addr, handler_cls)


def __getattr__(name: str) -> Any:
    if name == "webbrowser":
        import webbrowser as _wb
        globals()["webbrowser"] = _wb
        return _wb
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _write_json(path: Path, data: dict) -> None:
    # Publish only complete JSON, including when Windows refuses a replacement.
    tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _strip_session_choices(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    cleaned = {k: v for k, v in data.items() if k not in _SESSION_CHOICE_KEYS}
    if isinstance(cleaned.get("query"), dict):
        cleaned["query"] = {k: v for k, v in cleaned["query"].items() if k not in _SESSION_CHOICE_KEYS}
    return cleaned


def _view_fields(data: dict) -> dict:
    cleaned = _strip_session_choices(data)
    return {key: cleaned[key] for key in VIEW_KEYS if key in cleaned}


def _view_needs_stats(view: dict) -> bool:
    filters = view.get("col_filters", {})
    return bool(_STAT_COLUMNS.intersection(view.get("visible", [])) or
                any(isinstance(filters.get(key), dict) and any(
                    _parse_bound(filters[key].get(bound)) is not None for bound in ("min", "max")
                ) for key in _STAT_COLUMNS))


def _safe_profile_name(raw: Any) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(raw or "").strip()).strip(". ")
    if not cleaned or cleaned in (".", ".."):
        raise ValueError("Invalid profile name")
    return cleaned[:80]


def _profile_path(name: str) -> Path:
    safe = _safe_profile_name(name)
    path = (PROFILES_DIR / f"{safe}.json").resolve()
    if path.parent != PROFILES_DIR.resolve():
        raise ValueError("Profile path must stay inside logic/profiles")
    return path


def _weighing_preset_path(name: str) -> Path:
    safe = _safe_profile_name(name)
    EXPORTED_WEIGHINGS_DIR.mkdir(parents=True, exist_ok=True)
    path = (EXPORTED_WEIGHINGS_DIR / f"{safe}.json").resolve()
    if path.parent != EXPORTED_WEIGHINGS_DIR.resolve():
        raise ValueError("Weighing preset path must stay inside exports/weighings")
    return path


def _quick_filter_path(name: str) -> Path:
    safe = _safe_profile_name(name)
    QUICK_FILTERS_DIR.mkdir(parents=True, exist_ok=True)
    path = (QUICK_FILTERS_DIR / f"{safe}.json").resolve()
    if path.parent != QUICK_FILTERS_DIR.resolve():
        raise ValueError("Quick filter path must stay inside logic/quick_filters")
    return path


TACTICAL_ROLE_ZONES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Goalkeepers", ("GK-IP", "GK-OOP", "SK", "BGK", "NGK", "LHK")),
    ("Centre-Backs", ("CB-IP", "CB-OOP", "WCB-IP", "WCB-OOP", "BCB", "NCB", "ACB", "OCB", "CCB", "SCB", "CWD", "SWD")),
    ("Full-Backs & Wing-Backs", ("FB-IP", "FB-OOP", "WB-IP", "WB-OOP", "PWB-IP", "PWB-OOP", "IFB", "IWB", "AWB", "HFB", "PFB", "HWB")),
    ("Defensive Midfielders", ("DM-IP", "DM-OOP", "DLP", "HB", "BBM", "BBP", "DDM", "PDM", "SDM", "WDM")),
    ("Central Midfielders", ("CM-IP", "CM-OOP", "WCM-IP", "WCM-OOP", "MPM", "PCM", "SCM")),
    ("Wide Midfielders & Wingers", ("WM", "WMF", "W-IP", "W-OOP", "IW", "IOW", "PW", "IF", "WFD", "TWM", "OWM", "TW", "WOW")),
    ("Attacking Midfielders", ("AM-IP", "AM-OOP", "AP", "CHM", "FR", "SS", "OAM", "SAM", "TAM")),
    ("Forwards & Strikers", ("CFD-IP", "CFD-OOP", "DLF", "CHF", "F9", "P", "TF", "OCF", "SCF", "TCF")),
)


def _ordered_role_entries(engine: DwrsEngine) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    valid = set(engine.valid_roles)
    for zone_name, role_ids in TACTICAL_ROLE_ZONES:
        for r in role_ids:
            if r in valid and r not in seen:
                seen.add(r)
                out.append({
                    "id": r,
                    "phase": engine.role_phases[r],
                    "name": engine.role_display.get(r, r),
                    "zone": zone_name,
                })
    for r in engine.valid_roles:
        if r not in seen:
            out.append({
                "id": r,
                "phase": engine.role_phases[r],
                "name": engine.role_display.get(r, r),
                "zone": "Other",
            })
    return out


def _parse_bound(val: Any) -> float | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        fv = float(val)
        return fv if math.isfinite(fv) else None
    except (TypeError, ValueError):
        return None


IDX_PACE = ATTR_INDEX["Pace"]
IDX_ACC = ATTR_INDEX["Acceleration"]
IDX_STA = ATTR_INDEX["Stamina"]
IDX_JMP = ATTR_INDEX["Jumping Reach"]
ATTR_NAMES_ORDERED = tuple(ATTR_LIST)


@lru_cache(maxsize=512)
def _nat_meta(nid: int) -> tuple[str, str, str]:
    return (
        core_analyze.nation_flag(nid),
        core_analyze.nation_label(nid),
        core_analyze.nation_svg_key(nid),
    )


def _ensure_season_stats(conn: sqlite3.Connection, meta: dict[str, str], parser_mode: str = "rust") -> None:
    # Older snapshots already contain the season totals.
    if meta.get("stats_ready") != "0":
        return
    if isinstance(fmsave, _LazyFmsaveProxy) and fmsave.open is _LazyFmsaveProxy.open:
        _save_importer.ensure_season_stats_db(conn, meta, parser_mode=parser_mode)
        return
    path = Path(meta["save_path"])
    if not path.is_file() or _source_key(path) != meta["source_key"]:
        raise ValueError("Reload the save to read season statistics for this version.")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with core_analyze.save_snapshot(path) as snapshot, fmsave.open(snapshot) as save:
            stats = _season_stats(save)
    if _source_key(path) != meta["source_key"]:
        raise ValueError("The save changed while reading season statistics. Reload the save.")
    conn.executemany(
        "UPDATE players SET caps=?, apps=?, goals=?, assists=?, avg_rating=? WHERE save_uid=?",
        ((v["caps"], v["apps"], v["goals"], v["assists"],
          round(v["avg_rating"], 2) if v["avg_rating"] is not None else None, uid)
         for uid, v in stats.items()),
    )
    conn.execute("UPDATE meta SET value='1' WHERE key='stats_ready'")


# FM27 preferred-move bit IDs and their in-game English labels. Bits 48 and 53 have no label.
_TRAIT_NAMES = {
    0: "Runs With Ball Down Left",
    1: "Runs With Ball Down Right",
    2: "Runs With Ball Through Centre",
    3: "Gets Into Opposition Area",
    4: "Moves Into Channels",
    5: "Gets Forward Whenever Possible",
    6: "Plays Short Simple Passes",
    7: "Tries Killer Balls Often",
    8: "Shoots From Distance",
    9: "Shoots With Power",
    10: "Places Shots",
    11: "Curls Ball",
    12: "Likes To Round Keeper",
    13: "Likes To Try To Beat Offside Trap",
    14: "Uses Outside Of Foot",
    15: "Marks Opponent Tightly",
    16: "Winds Up Opponents",
    17: "Argues With Officials",
    18: "Plays With Back To Goal",
    19: "Comes Deep To Get Ball",
    20: "Plays One-Twos",
    21: "Likes To Lob Keeper",
    22: "Dictates Tempo",
    23: "Attempts Overhead Kicks",
    24: "Looks For Pass Rather Than Attempting To Score",
    25: "Plays No Through Balls",
    26: "Stops Play",
    27: "Knocks Ball Past Opponent",
    28: "Moves Ball To Right Foot Before Dribble Attempt",
    29: "Moves Ball To Left Foot Before Dribble Attempt",
    30: "Dwells On Ball",
    31: "Arrives Late In Opponents' Area",
    32: "Tries To Play Way Out Of Trouble",
    33: "Stays Back At All Times",
    34: "Avoids Using Weaker Foot",
    35: "Tries Tricks",
    36: "Tries Long Range Free Kicks",
    37: "Dives Into Tackles",
    38: "Does Not Dive Into Tackles",
    39: "Cuts Inside From Both Wings",
    40: "Hugs Line",
    41: "Gets Crowd Going",
    42: "Tries First Time Shots",
    43: "Tries Long Range Passes",
    44: "Likes Ball Played Into Feet",
    45: "Hits Free Kicks With Power",
    46: "Likes To Beat Opponent Repeatedly",
    47: "Likes To Switch Ball To Wide Areas",
    49: "Play Football For as Long as Possible",
    50: "Possesses Long Flat Throw",
    51: "Runs With Ball Often",
    52: "Runs With Ball Rarely",
    54: "Does not Move Into Channels",
    55: "Uses Long Throw To Start Counter Attacks",
    56: "Refrains From Taking Long Shots",
    57: "Cuts Inside From Left Wing",
    58: "Cuts Inside From Right Wing",
    59: "Crosses Early",
    60: "Brings Ball Out of Defence",
    61: "Demands to Take Free Kicks",
    62: "Demands to Take Penalties",
    63: "Plays Ball With Feet",
}


def _skill_names(ids: bytes | None) -> list[str] | None:
    if ids is None:
        return None
    return [_TRAIT_NAMES.get(i) or f"Unidentified skill (ID {i})" for i in ids]


def _club_gender_value(club: Any) -> int | None:
    """Return fmsave ClubGender int (0=MEN, 1=WOMEN) when known cleanly."""
    g = getattr(club, "gender", None)
    if g is None:
        return None
    lbl = getattr(getattr(g, "label", None), "name", "")
    if lbl == "MEN":
        return 0
    if lbl == "WOMEN":
        return 1
    raw = getattr(g, "raw", g)
    if not isinstance(raw, bool) and raw in (0, 1):
        return int(raw)
    return None


def _player_gender_code(p: Any, club_genders: dict[int, int]) -> int:
    """Infer player gender from fmsave's exposed ClubGender fields (-1 unknown, 0 men, 1 women)."""
    found_men = False
    for u in (
        getattr(p, "club_uid", None),
        getattr(p, "loan_parent_club_uid", None),
        getattr(p, "team_club_uid", None),
    ):
        if u is not None:
            g = club_genders.get(u)
            if g == 1:
                return 1
            if g == 0:
                found_men = True
    if found_men:
        return 0
    for u in (getattr(p, "home_grown_club_uids", ()) or ()):
        if u is not None:
            g = club_genders.get(u)
            if g == 1:
                return 1
            if g == 0:
                found_men = True
    return 0 if found_men else -1


# Preferred-move trait names (delegated parsing helpers reside in save_importer.py)


_DB_NUM_COL: dict[str, str] = {
    "uid": "uid", "age": "age", "ca": "ca", "pa": "pa", "gap": "gap",
    "dev_pct": "dev_pct", "ga_dev_pct": "ga_dev_pct", "proj_ca": "proj_ca",
    "prof": "prof", "amb": "amb", "det": "det", "work_rate": "work_rate",
    "nat_fit": "nat_fit", "pres": "pres", "cons": "cons",
    "imp_m": "imp_m", "inj": "inj",
    "loyalty": "loyalty", "adaptability": "adaptability",
    "sportsmanship": "sportsmanship", "temperament": "temperament",
    "controversy": "controversy", "versatility": "versatility",
    "dirtiness": "dirtiness",
    "rep_current": "rep_current", "rep_home": "rep_home", "rep_world": "rep_world",
    "rep_bucket": "rep_bucket", "club_reputation": "club_reputation",
    "pace": "pace", "acc": "acc", "sta": "sta", "jmp": "jmp",
    "height_cm": "height_num", "left_foot": "left_foot",
    "right_foot": "right_foot", "skill_count": "length(skill_ids)", "value": "value_num",
    "release_clause": "release_clause_num",
    "wage_wk": "wage_wk_num", "wage_mo": "(wage_yr_num / 12.0)", "wage_yr": "wage_yr_num",
    "caps": "caps", "apps": "apps", "goals": "goals",
    "assists": "assists", "avg_rating": "avg_rating",
    "best_ip_score": "best_ip_score", "best_oop_score": "best_oop_score",
    "pure_ip_score": "pure_ip_score", "pure_oop_score": "pure_oop_score",
}
_DB_SUMMABLE_SORT_COL: dict[str, str] = {
    **_DB_NUM_COL,
    "best_ip": "best_ip_score", "best_oop": "best_oop_score",
    "pure_ip": "pure_ip_score", "pure_oop": "pure_oop_score",
}
_DB_SORT_COL: dict[str, str] = {
    **_DB_SUMMABLE_SORT_COL,
    "name": "name_l", "club": "club_l", "nation": "nation_code",
    "birth_date": "birth_date", "contract_end": "contract_end_str",
    "squad_status": "squad_status", "on_loan": "on_loan",
    "positions": "positions",
}
_TEXT_DB_COL: dict[str, str] = {
    "name": "name_l", "club": "club_l", "nation": "nation_search",
    "birth_date": "birth_date", "contract_end": "contract_end_str",
    "squad_status": "squad_status",
}


def _resolve_sort_term(
    key: str, target_role: str | None, engine: DwrsEngine
) -> tuple[str, tuple[Any, ...], str | None, str | None, bool]:
    """Return (sql_expr, bind_args, db_col, role_id, is_numeric_summable) for one sort key."""
    if key.startswith("role:"):
        rid = key[5:]
        if rid in engine.role_weights:
            return "COALESCE(role_score(row_id, attr_vec, pos_tuple, ?), 0)", (rid,), None, rid, True
        return "(0 + 0)", (), None, None, False
    if key == "role":
        if target_role:
            return "display_score(COALESCE(role_score(row_id, attr_vec, pos_tuple, ?), 0))", (target_role,), None, target_role, True
        return "(0 + 0)", (), None, None, False
    if key.startswith("attr:"):
        idx = ATTR_INDEX.get(key[5:])
        if idx is not None:
            return f"attribute(attr_vec, {idx})", (), None, None, True
        return "(0 + 0)", (), None, None, False
    if key in _DB_SUMMABLE_SORT_COL:
        col = _DB_SUMMABLE_SORT_COL[key]
        return col, (), col, None, True
    if key in _DB_SORT_COL:
        col = _DB_SORT_COL[key]
        return col, (), col, None, False
    return "proj_ca", (), "proj_ca", None, False


def _result_row(
    r: sqlite3.Row | dict[str, Any], scores: dict[str, float], req_roles: Iterable[str],
    target_role: str | None, extra: dict | None, full_roles: bool, attr_names: tuple[str, ...] | None = None,
    *, include_skills: bool = True, loan_parent_club: str = "",
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "uid": r["uid"],
        "save_uid": r["save_uid"],
        "name": r["name"],
        "age": r["age"],
        "birth_date": r["birth_date"] or "",
        "club": r["club"],
        "club_uid": r["club_uid"],
        "nation": r["nation_flags"] or "",
        "nation_code": r["nation_code"] or "",
        "nation_keys": [k for k in (r["nation_keys"] or "").split(",") if k],
        "height_cm": f"{r['height_num']} cm" if r["height_num"] > 0 else "",
        "height_num": r["height_num"],
        "left_foot": r["left_foot"],
        "right_foot": r["right_foot"],
        "positions": r["positions"] or "",
        "is_gk": bool(r["is_gk"]),
        "caps": r["caps"],
        "apps": r["apps"],
        "goals": r["goals"],
        "assists": r["assists"],
        "avg_rating": r["avg_rating"],
        "ca": r["ca"],
        "pa": r["pa"] if r["pa"] >= 0 else "",
        "gap": r["gap"],
        "dev_pct": r["dev_pct"],
        "ga_dev_pct": r["ga_dev_pct"],
        "proj_ca": r["proj_ca"],
        "prof": r["prof"],
        "amb": r["amb"],
        "det": r["det"],
        "work_rate": r["work_rate"],
        "nat_fit": r["nat_fit"],
        "pres": r["pres"],
        "cons": r["cons"],
        "imp_m": r["imp_m"],
        "inj": r["inj"],
        "loyalty": r["loyalty"],
        "adaptability": r["adaptability"],
        "sportsmanship": r["sportsmanship"],
        "temperament": r["temperament"],
        "controversy": r["controversy"],
        "versatility": r["versatility"],
        "dirtiness": r["dirtiness"],
        "rep_current": r["rep_current"],
        "rep_home": r["rep_home"],
        "rep_world": r["rep_world"],
        "rep_bucket": r["rep_bucket"],
        "club_reputation": r["club_reputation"],
        "pace": r["pace"],
        "acc": r["acc"],
        "sta": r["sta"],
        "jmp": r["jmp"],
        "best_ip_role": r["best_ip_role"],
        "best_ip_score": r["best_ip_score"],
        "best_oop_role": r["best_oop_role"],
        "best_oop_score": r["best_oop_score"],
        "pure_ip_role": r["pure_ip_role"],
        "pure_ip_score": r["pure_ip_score"],
        "pure_oop_role": r["pure_oop_role"],
        "pure_oop_score": r["pure_oop_score"],
        "target_role": target_role or "",
        "target_score": round(scores.get(target_role, 0.0), 1) if target_role else None,
        "value": core_analyze.format_money(r["value_num"]) if r["value_num"] >= 0 else "",
        "value_num": r["value_num"],
        "release_clause": core_analyze.format_money(r["release_clause_num"]) if (r["release_clause_num"] is not None and r["release_clause_num"] > 0) else "",
        "release_clause_num": r["release_clause_num"],
        "release_clause_info": r["release_clause_info"] or "",
        "wage": core_analyze.format_money(r["wage_yr_num"]) if r["wage_wk_num"] > 0 else "",
        "wage_yr": core_analyze.format_money(r["wage_yr_num"]) if r["wage_wk_num"] > 0 else "",
        "wage_yr_num": r["wage_yr_num"],
        "wage_mo": core_analyze.format_money(r["wage_yr_num"] / 12.0) if r["wage_wk_num"] > 0 else "",
        "wage_mo_num": r["wage_yr_num"] / 12.0,
        "wage_wk": core_analyze.format_money(r["wage_wk_num"]) if r["wage_wk_num"] > 0 else "",
        "wage_wk_num": r["wage_wk_num"],
        "contract_end": r["contract_end_str"] or "",
        "squad_status": r["squad_status"] or "",
        "on_loan": "Yes" if r["on_loan"] else "",
        "loan_parent_club": loan_parent_club if r["on_loan"] else "",
        "attrs": (dict(zip(ATTR_NAMES_ORDERED, r["attr_vec"])) if attr_names is None else
                  {name: r["attr_vec"][ATTR_INDEX[name]] for name in attr_names}),
        "extra": extra or {},
        "role_scores": {rid: scores[rid] for rid in req_roles if rid in scores},
    }
    if full_roles:
        result["all_scores"] = scores
    if include_skills:
        skill_ids = r["skill_ids"]
        result["skill_count"] = len(skill_ids) if skill_ids is not None else None
        result["skills"] = _skill_names(skill_ids)
    return result


class AnalyzerState:
    """SQLite-backed player queries for the local UI."""

    def __init__(self, save_override: str | None = None, *, prewarm: bool = True) -> None:
        self._lock = threading.RLock()
        PROFILES_DIR.mkdir(parents=True, exist_ok=True)
        self.config: dict[str, Any] = core_analyze.load_config(CONFIG_PATH)
        self.config["privacy"] = _normalize_privacy_config(self.config.get("privacy"))
        self.active_view = _view_fields(self.config.pop("last_view", {}))
        self.active_profile = ""
        self.profile_notice = ""
        self._view_revisions: dict[str, int] = {}
        auto = self._read_default_profile_data()
        if auto is not None:
            self._merge_settings_dict(self.config, auto)
            self.active_view = _view_fields(auto)
            self.active_profile = _safe_profile_name(self.config["default_profile"])
        elif self.config.get("default_profile"):
            self.profile_notice = f"Could not open auto-load profile {self.config['default_profile']!r}. Using your saved view."
        self.engine: DwrsEngine = self._build_engine(self.config["dwrs"])
        self._strict_engines: dict[bool, DwrsEngine] = {}
        self._empirical_role_engine: DwrsEngine | None = None
        self._player_count: int = 0
        self.save_info: Any = None
        self.save_path: Path | None = None
        self._loaded_source_key: str | None = None
        self.managed_club_uid: int | None = None
        self.managed_club_name: str = ""
        self.managed_club_nation_id: int | None = None
        self.active_export: ExportedFilter | None = None
        self.active_export_paths: list[str] = []
        self._exp_cond = threading.Condition()
        self._exp_cache: list[dict[str, Any]] = []
        self._exp_sig: tuple[tuple[str, int, int], ...] = ()
        self._exp_ver: int = 0
        self._exp_closing: bool = False
        self._exp_watcher: _ExportDirWatcher | None = None
        self._on_exports_changed: Callable[[], None] | None = None
        self._parallel: ParallelEvaluator | None = (
            ParallelEvaluator(idle_release_seconds=1.5, on_idle_release=self._on_parallel_idle_reap)
            if (prewarm or HAS_RUST_CORE)
            else None
        )
        self._role_score_cache: OrderedDict[tuple[str, int], array] = OrderedDict()
        self._store: CompactPlayerStore | None = None
        self._slab: PlayerSlab | None = None
        self._db_verified_sig: tuple[int, int, int] | None = None
        self._shortlist_path: Path = LOGIC_DIR / "shortlist.json"
        self._shortlist_by_save: dict[str, list[int]] = self._load_shortlist_disk()
        self._adv_stats_cache: dict[str, Any] | None = None
        self._adv_stats_key: str = ""
        self._adv_stats_lock = threading.RLock()
        self._stats_history_decode_lock = threading.Lock()
        self._stats_season_gen: int = 0
        self._stats_active_season: str = "current"
        self._stats_active_real_count: int | None = None
        self._stats_history_loaded: bool = False
        self._stats_history_key: str = ""
        self._stats_history_supported: bool = True
        self._stats_available_years: list[dict[str, Any]] = []
        self._stats_season_bundles_z: dict[str, tuple[bytes, bytes, int, int]] = {}
        self._clubs_save_extras: dict[int, dict[str, Any]] = {}
        self._clubs_extras_key: str = ""
        self._query_cancel_lock = threading.Lock()
        self._active_query_token: CancelToken | None = None
        self._meta_lock = threading.RLock()
        self._facepack = FacepackResolver()
        self._last_drawer_vec: tuple[str, int, tuple[int, ...], tuple[int, ...], bool, int | None, int | None] | None = None
        self._updater = UpdateManager(dependency_status=self._local_dependencies)
        self._session_stats = SessionStatsTracker(
            install_id=str(self.config.get("stats_client_id") or "").strip(),
        )
        self._session_stats_started = False
        self._parser_compat: dict[str, Any] = {}
        self._run_startup_parser_compat_check(persist=True, allow_subproc=False, check_layouts=False)
        if save_override:
            self.load_save(core_analyze.resolve_save_path(save_override, self.config), include_stats=True)

    def _invalidate_db_sig(self) -> None:
        self._db_verified_sig = None

    def _record_db_sig(self) -> None:
        if SAVE_DB_PATH.is_file():
            st = SAVE_DB_PATH.stat()
            self._db_verified_sig = (st.st_ino, st.st_mtime_ns, st.st_size)
        else:
            self._db_verified_sig = None

    def _ensure_slab(self, conn: sqlite3.Connection) -> PlayerSlab | None:
        if not self._loaded_source_key:
            return None
        if self._slab is not None and self._slab.source_key == self._loaded_source_key:
            return self._slab
        raw_cur = sqlite3.Connection.cursor(conn)
        raw_cur.row_factory = None  # Stream compact 5-tuples directly without Row/list copies
        raw_cur.execute("SELECT row_id, age, attr_vec, pos_tuple, dev_inputs FROM players ORDER BY row_id")
        try:
            self._slab = PlayerSlab.from_cursor(self._loaded_source_key, self._player_count, raw_cur)
        finally:
            raw_cur.close()
        return self._slab

    def _cancel_inflight_query(self) -> None:
        with self._query_cancel_lock:
            tok = self._active_query_token
            if tok is not None:
                tok.cancel()

    def _begin_query_token(self) -> CancelToken:
        tok = CancelToken()
        with self._query_cancel_lock:
            prev = self._active_query_token
            self._active_query_token = tok
            if prev is not None:
                prev.cancel()
        return tok

    def _on_parallel_idle_reap(self) -> None:
        """Drop transient slab buffers and return freed pages to the OS after parallel workers go idle."""
        self.trim_memory(drop_role_cache=False)

    def trim_memory(
        self,
        *,
        drop_role_cache: bool = False,
        release_workers: bool = False,
        drop_stats_cache: bool = False,
        drop_clubs_cache: bool = False,
    ) -> None:
        """Release transient query slab / ephemeral Rust stats & clubs caches / idle workers & compact OS heap."""
        if release_workers and self._parallel is not None:
            try:
                self._parallel.release_if_idle()
            except Exception:
                pass
        trimmed = False
        if self._lock.acquire(blocking=False):
            try:
                trimmed = True
                self._slab = None
                if drop_role_cache:
                    self._role_score_cache.clear()
                    self._strict_engines.clear()
                    self._empirical_role_engine = None
                    if self._store is not None:
                        self._store.release_caches()
                    try:
                        import compact_store as _cs_mod
                        _cs_mod.clear_module_caches()
                    except Exception:
                        pass
                    try:
                        _save_importer.clear_importer_caches()
                    except Exception:
                        pass
                    try:
                        rust_bridge.clear_bridge_caches()
                    except Exception:
                        pass
                else:
                    if drop_stats_cache and self._store is not None:
                        self._store.release_stats_cache()
                    if drop_clubs_cache and self._store is not None:
                        self._store.release_clubs_cache()
            finally:
                self._lock.release()
        if trimmed:
            _trim_working_set()

    def prewarm_parallel_pool(self) -> None:
        if self._parallel is not None:
            self._parallel.prewarm_async()

    def start_startup_update_check(self) -> None:
        self._updater.check_once_async()
        self._auto_slim_venv_once_async()
        threading.Thread(
            target=self._run_startup_parser_compat_check_bg,
            daemon=True,
            name="fm27-parser-compat",
        ).start()

    def start_session_stats(self) -> None:
        """Install lightweight in-memory error capture and log the one-time app-open count."""
        _install_error_hooks()
        with self._lock:
            if self._session_stats_started:
                return
            self._session_stats_started = True
            inst_id = str(self.config.get("stats_client_id") or "").strip()
            if not inst_id:
                inst_id = uuid.uuid4().hex
                with self._meta_lock:
                    self.config["stats_client_id"] = inst_id
                try:
                    disk = core_analyze.load_config(CONFIG_PATH)
                    if not disk.get("stats_client_id"):
                        disk["stats_client_id"] = inst_id
                        _write_json(CONFIG_PATH, disk)
                except Exception:
                    pass
            self._session_stats.install_id = inst_id
        atexit.register(self.stop_session_stats)
        self._session_stats.send_open_once()

    def stop_session_stats(self) -> None:
        """Log the one-time app-close session duration (idempotent, non-blocking fallback)."""
        if self._session_stats_started:
            self._session_stats.send_close_once()

    def collect_bug_diagnostics(self, *, zoom_pct: int = 100, include_errors: bool = True) -> dict[str, Any]:
        return _collect_bug_diagnostics(self, zoom_pct=zoom_pct, include_errors=include_errors)

    def submit_bug_report(self, **kwargs: Any) -> dict[str, Any]:
        return _submit_bug_report(**kwargs)

    @staticmethod
    def record_runtime_error(context: str, exc_or_text: Any) -> None:
        _record_bug_error(context, exc_or_text)

    def _run_startup_parser_compat_check_bg(self) -> None:
        try:
            self._run_startup_parser_compat_check(persist=True, allow_subproc=True, check_layouts=True)
        except Exception:
            pass

    @staticmethod
    def _cli_python_executable() -> Path:
        py_cli = Path(sys.executable)
        if os.name == "nt" and py_cli.name.lower() == "pythonw.exe":
            cand_py = py_cli.with_name("python.exe")
            if cand_py.is_file():
                return cand_py
        return py_cli

    def _probe_save_parser_compat(self, *, allow_subproc: bool = True, check_layouts: bool = True) -> dict[str, Any]:
        """Check whether fm_rust_core is compatible with installed fmsave layouts without bloating GUI RAM."""
        if not check_layouts:
            if not rust_bridge.HAS_RUST_CORE or rust_bridge._LIB is None:
                return {
                    "compatible": False,
                    "reason": "rust_missing",
                    "detail": "Native Rust core binary (fm_rust_core) is missing or failed to load.",
                    "core_version": 0,
                    "fmsave_version": str(getattr(fmsave, "__version__", "") or ""),
                }
            try:
                core_ver = int(rust_bridge._LIB.fm_core_version())
            except Exception:
                core_ver = 0
            if core_ver < rust_bridge._EXPECTED_CORE_VERSION or not hasattr(rust_bridge._LIB, "fm_decode_save_players"):
                return {
                    "compatible": False,
                    "reason": "rust_outdated",
                    "detail": f"Rust core ABI v{core_ver} is older than required v{rust_bridge._EXPECTED_CORE_VERSION}.",
                    "core_version": core_ver,
                    "fmsave_version": str(getattr(fmsave, "__version__", "") or ""),
                }
            return {
                "compatible": True,
                "reason": "ok",
                "detail": f"Rust multi-core v{core_ver} ready.",
                "core_version": core_ver,
                "fmsave_version": str(getattr(fmsave, "__version__", "") or ""),
            }

        patched_probe = getattr(rust_bridge.check_save_parser_compatibility, "__module__", "") != "rust_bridge"
        mocked_fmsave = not (isinstance(fmsave, _LazyFmsaveProxy) and fmsave.open is _LazyFmsaveProxy.open)
        if (
            allow_subproc
            and not patched_probe
            and not mocked_fmsave
            and "fmsave" not in sys.modules
            and not os.environ.get("PYTEST_CURRENT_TEST")
        ):
            try:
                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                env = dict(os.environ)
                env.pop("PYTHONDONTWRITEBYTECODE", None)
                res = subprocess.run(
                    [str(self._cli_python_executable()), str(LOGIC_DIR / "save_importer.py"), "--check-compat"],
                    capture_output=True,
                    text=True,
                    env=env,
                    creationflags=flags,
                    timeout=15,
                )
                if res.returncode == 0 and res.stdout.strip():
                    data = json.loads(res.stdout.strip().splitlines()[-1])
                    if isinstance(data, dict) and "compatible" in data:
                        return data
            except Exception:
                pass
        return rust_bridge.check_save_parser_compatibility(
            fmsave_mod=fmsave if mocked_fmsave else None
        )

    def _run_startup_parser_compat_check(
        self,
        *,
        persist: bool = True,
        allow_subproc: bool = True,
        check_layouts: bool = True,
    ) -> dict[str, Any]:
        """Run startup parser compatibility check with bidirectional auto-fallback.

        - Default mode is 'rust'.
        - If mode is 'rust' and Rust core is missing/outdated/incompatible with installed fmsave,
          auto-switch to 'python' and mark save_parser_auto_switched=True.
        - Vice versa: if mode is 'python' ONLY because of a previous auto-switch
          (save_parser_auto_switched=True) and Rust is compatible again, restore 'rust'.
        - Respects explicit manual 'python' selection (save_parser_auto_switched=False).
        """
        compat = self._probe_save_parser_compat(allow_subproc=allow_subproc, check_layouts=check_layouts)
        is_compat = bool(compat.get("compatible", False))
        detail = str(compat.get("detail") or compat.get("reason") or "")
        with self._lock:
            with self._meta_lock:
                self._parser_compat = dict(compat)
                cur_mode = str(self.config.get("save_parser_mode") or "rust").strip().lower()
                if cur_mode not in ("rust", "python"):
                    cur_mode = "rust"
                auto_sw = bool(self.config.get("save_parser_auto_switched", False))
                old_reason = str(self.config.get("save_parser_auto_reason") or "")
                changed = False

                if cur_mode == "rust" and not is_compat:
                    self.config["save_parser_mode"] = "python"
                    self.config["save_parser_auto_switched"] = True
                    self.config["save_parser_auto_reason"] = detail
                    changed = True
                elif cur_mode == "python" and auto_sw and is_compat and check_layouts:
                    self.config["save_parser_mode"] = "rust"
                    self.config["save_parser_auto_switched"] = False
                    self.config["save_parser_auto_reason"] = ""
                    changed = True
                elif cur_mode == "python" and auto_sw and not is_compat and detail != old_reason:
                    self.config["save_parser_auto_reason"] = detail
                    changed = True
                new_mode = self.config.get("save_parser_mode", "rust")
                new_auto = bool(self.config.get("save_parser_auto_switched", False))
                new_reason = str(self.config.get("save_parser_auto_reason") or "")

            if changed and persist:
                try:
                    disk = core_analyze.load_config(CONFIG_PATH)
                    disk["save_parser_mode"] = new_mode
                    disk["save_parser_auto_switched"] = new_auto
                    disk["save_parser_auto_reason"] = new_reason
                    _write_json(CONFIG_PATH, disk)
                except Exception:
                    pass
        return self.save_parser_status()

    def effective_save_parser_mode(self) -> str:
        with self._meta_lock:
            mode = str(self.config.get("save_parser_mode") or "rust").strip().lower()
            is_compat = bool(self._parser_compat.get("compatible", True))
        if mode not in ("rust", "python"):
            mode = "rust"
        if mode == "rust" and not is_compat:
            return "python"
        return mode

    def save_parser_status(self) -> dict[str, Any]:
        with self._lock:
            compat = dict(self._parser_compat)
            configured = str(self.config.get("save_parser_mode") or "rust").strip().lower()
            if configured not in ("rust", "python"):
                configured = "rust"
            is_compat = bool(compat.get("compatible", False))
            auto_sw = bool(self.config.get("save_parser_auto_switched", False))
            reason = str(self.config.get("save_parser_auto_reason") or compat.get("detail") or "")
            effective = "rust" if (configured == "rust" and is_compat) else "python"
            return {
                "configured_mode": configured,
                "effective_mode": effective,
                "compatible": is_compat,
                "auto_switched": auto_sw,
                "reason": reason if (auto_sw or not is_compat) else "",
                "detail": str(compat.get("detail") or ""),
                "rust_core_version": int(compat.get("core_version") or 0),
                "fmsave_version": str(compat.get("fmsave_version") or ""),
            }

    @staticmethod
    def _auto_slim_venv_once_async() -> None:
        """Auto-reclaim ~179 MB of legacy v1.0.0/v1.0.1 PySide6 bloat on first launch after an in-app update."""
        venv_dir = LOGIC_DIR / ".venv"
        if not venv_dir.is_dir():
            return
        if os.name == "nt":
            sp: Path | None = venv_dir / "Lib" / "site-packages"
        else:
            sp = None
            for lib_name in ("lib", "lib64"):
                lib_dir = venv_dir / lib_name
                if lib_dir.is_dir():
                    found = next(lib_dir.glob("python*/site-packages"), None)
                    if found is not None and found.is_dir():
                        sp = found
                        break
        if sp is None or not sp.is_dir():
            return
        ps6 = sp / "PySide6"
        if not ps6.is_dir():
            return
        if not (
            (ps6 / "qml").is_dir()
            or (ps6 / "translations").is_dir()
            or (ps6 / "opengl32sw.dll").is_file()
            or (ps6 / "Qt" / "qml").is_dir()
        ):
            return

        def _bg_slim() -> None:
            try:
                import importlib.util as _ilu
                app_py = LOGIC_DIR.parent / "app.py"
                if not app_py.is_file():
                    return
                spec = _ilu.spec_from_file_location("_fm_bg_slim", app_py)
                if spec is not None and spec.loader is not None:
                    mod = _ilu.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    if hasattr(mod, "slim_venv_bloat"):
                        mod.slim_venv_bloat(venv_dir)
            except Exception:
                pass

        threading.Thread(target=_bg_slim, daemon=True, name="fm27-venv-autoslim").start()

    def _local_dependencies(self) -> dict[str, Any]:
        return {
            "fmsave": check_local_fmsave(LOGIC_DIR),
            **check_local_exporter(self.config.get("fm_game_dir")),
        }

    def set_on_updates_changed(self, callback: Callable[[dict[str, Any]], None] | None) -> None:
        self._updater.set_on_status_changed(callback)

    def updates_status(self) -> dict[str, Any]:
        return self._updater.status()

    def check_updates_now(self) -> dict[str, Any]:
        return self._updater.check_now()

    def open_local_update_folder(self) -> None:
        folder = update_folder()
        folder.mkdir(parents=True, exist_ok=True)
        open_folder_in_os(folder)

    def install_app_update(self) -> dict[str, Any]:
        return self._updater.manual_install_app_update()

    def install_local_fmsave(self) -> dict[str, Any]:
        if not check_local_fmsave(LOGIC_DIR)["installed"]:
            install_missing_fmsave(Path(sys.executable), LOGIC_DIR)
        return {"updates": self._updater.check_now()}

    def install_local_exporter(
        self, *, on_progress: Callable[[str, bool], None] | None = None,
        cancel_wait: threading.Event | None = None,
    ) -> dict[str, Any]:
        snapshot = self._local_dependencies()
        if snapshot["bepinex"]["installed"] and snapshot["exporter"]["installed"]:
            if snapshot["exporter"]["update_available"]:
                if on_progress is not None and cancel_wait is not None:
                    if is_football_manager_running():
                        on_progress("Save and close Football Manager. The exporter update will start when it exits.", True)
                        while not cancel_wait.wait(2):
                            if not is_football_manager_running():
                                break
                    if cancel_wait.is_set():
                        return {"updates": self._updater.status(), "cancelled": True}
                    on_progress("Updating FM View Exporter. Please wait…", False)
                changed = upgrade_bundled_exporter(self.config.get("fm_game_dir"))
                if not changed and self._local_dependencies()["exporter"]["update_available"]:
                    raise RuntimeError("FMPY27 could not safely identify the installed exporter DLL. Check the FM27 folder in Setup.")
            return {"updates": self._updater.check_now()}
        install = self.auto_install_bepinex({})
        return {**install, "updates": self._updater.check_now()}

    def _clear_role_cache(self) -> None:
        self._role_score_cache.clear()
        self._strict_engines.clear()
        self._empirical_role_engine = None
        self._last_drawer_vec = None

    def _role_column_engine(self, use_strict_roles: bool) -> tuple[DwrsEngine, str]:
        """Return engine & cache key for individual role:* columns.
        When rating_mode == 'strict', role-specific columns use empirical role ratings by default
        (use_strict_roles=False) unless the user explicitly checks the positional-group toggle."""
        base_key = _rating_keys(self.config)["dwrs_key"]
        if use_strict_roles or str(self.config["dwrs"].get("rating_mode", "strict")) != "strict":
            return self.engine, base_key
        eng = self._empirical_role_engine
        if eng is None:
            dwrs_cfg = {**self.config["dwrs"], "rating_mode": "empirical"}
            eng = self._build_engine(dwrs_cfg)
            self._empirical_role_engine = eng
        return eng, base_key + "|role_emp"

    def resolve_face(self, uid: int) -> Path | None:
        with self._meta_lock:
            fp_dir = self.config.get("facepack_dir")
        return self._facepack.resolve(fp_dir, uid)

    def resolve_face_nonblocking(
        self,
        uid: int,
        on_ready: Callable[[], None] | None = None,
    ) -> tuple[Path | None, bool]:
        with self._meta_lock:
            fp_dir = self.config.get("facepack_dir")
        return self._facepack.resolve_nonblocking(fp_dir, uid, on_ready=on_ready)

    def clear_facepack_callbacks(self) -> None:
        self._facepack.clear_ready_callbacks()

    def on_loan_uids(self) -> set[int]:
        with self._lock:
            store = self._store
            if store is None:
                return set()
            return set(store.on_loan_uids())

    def club_name_for_uid(self, club_uid: int | None) -> str:
        if club_uid is None or isinstance(club_uid, bool):
            return ""
        try:
            cuid_i = int(club_uid)
        except (TypeError, ValueError):
            return ""
        if cuid_i < 0:
            return ""
        with self._lock:
            store = self._store
            if store is None:
                return ""
            return str(store.club_names_by_uid().get(cuid_i, ""))

    def loan_parent_club_for_uid(self, uid: int) -> str:
        """Fast O(log N) lookup of a loaned player's parent club name (empty if unavailable or self-loan)."""
        with self._lock:
            store = self._store
            if store is None:
                return ""
            row = store.get_row_by_uid(int(uid), light=True)
            if not row or not row.get("on_loan"):
                return ""
            lp_uid = row.get("loan_parent_club_uid")
            if lp_uid is None or isinstance(lp_uid, bool) or lp_uid == row.get("club_uid"):
                return ""
            try:
                lp_i = int(lp_uid)
            except (TypeError, ValueError):
                return ""
            if lp_i < 0:
                return ""
            cname = str(store.club_names_by_uid().get(lp_i, "")).strip()
            cur_club = str(row.get("club") or "").strip()
            if cname and cur_club and cname.lower() == cur_club.lower():
                return ""
            return cname

    def stop_watches(self) -> None:
        with self._exp_cond:
            self._exp_closing = True
            self._exp_cond.notify_all()
        if self._exp_watcher is not None:
            self._exp_watcher.stop()
            self._exp_watcher = None

    def close(self) -> None:
        self.stop_session_stats()
        try:
            atexit.unregister(self.stop_session_stats)
        except Exception:
            pass
        self._cancel_inflight_query()
        self.stop_watches()
        with self._lock:
            self._invalidate_db_sig()
            old_store = self._store
            self._store = None
            if old_store is not None:
                old_store.close()
            self._slab = None
            self._player_count = 0
            self.save_info = None
            with self._meta_lock:
                self.save_path = None
            self._loaded_source_key = None
            self._clear_role_cache()
            self._clear_stats_season_cache_locked()
            self._clubs_save_extras = {}
            self._clubs_extras_key = ""
            self._facepack.clear()
            if self._parallel is not None:
                self._parallel.close()
                self._parallel = None

    @staticmethod
    def _merge_settings_dict(config: dict, src: dict) -> None:
        cur_code = str(src.get("currency", "")).strip().upper()
        if cur_code in core_analyze.CURRENCIES:
            config["currency"] = cur_code
        if "eur_per_gbp" in src and not isinstance(src["eur_per_gbp"], bool):
            try:
                rate_v = float(src["eur_per_gbp"])
                if math.isfinite(rate_v) and rate_v > 0:
                    config["eur_per_gbp"] = rate_v
            except (TypeError, ValueError):
                pass
        if "save_parser_mode" in src:
            pm = str(src["save_parser_mode"] or "rust").strip().lower()
            if pm in ("rust", "python"):
                config["save_parser_mode"] = pm
                if "save_parser_auto_switched" not in src:
                    config["save_parser_auto_switched"] = False
                    config["save_parser_auto_reason"] = ""
        if "save_parser_auto_switched" in src:
            config["save_parser_auto_switched"] = bool(src["save_parser_auto_switched"])
        if "save_parser_auto_reason" in src:
            config["save_parser_auto_reason"] = str(src["save_parser_auto_reason"] or "")
        if isinstance(src.get("ui"), dict):
            cur_ui = dict(UI_THEME_DEFAULTS)
            if isinstance(config.get("ui"), dict):
                cur_ui.update(config["ui"])
            for k in UI_THEME_DEFAULTS:
                if k in src["ui"]:
                    cur_ui[k] = src["ui"][k]
            config["ui"] = cur_ui
        if isinstance(src.get("privacy"), dict):
            cur_priv = _normalize_privacy_config(config.get("privacy"))
            merged_priv = {**cur_priv, **src["privacy"]}
            config["privacy"] = _normalize_privacy_config(merged_priv)
        elif "privacy" not in config:
            config["privacy"] = _normalize_privacy_config(None)
        for section in FORMULA_DEFAULTS:
            if isinstance(src.get(section), dict):
                target = config.get(section)
                if not isinstance(target, dict):
                    target = {}
                    config[section] = target
                sec_src = dict(src[section])
                if section == "dwrs":
                    if "min_position_rating" in sec_src:
                        try:
                            sec_src["min_position_rating"] = max(1, min(20, int(sec_src["min_position_rating"])))
                        except (TypeError, ValueError):
                            sec_src["min_position_rating"] = 15
                    if "pos_familiarity_boost" in sec_src:
                        sec_src["pos_familiarity_boost"] = normalize_pos_familiarity_boost(sec_src["pos_familiarity_boost"])
                    if "pos_familiarity_scope" in sec_src:
                        sec_src["pos_familiarity_scope"] = normalize_pos_familiarity_scope(sec_src["pos_familiarity_scope"])
                    if "custom_role_familiarity" in sec_src:
                        sec_src["custom_role_familiarity"] = normalize_custom_role_familiarity(sec_src["custom_role_familiarity"])
                    if "custom_synergies" in sec_src:
                        sec_src["custom_synergies"] = normalize_custom_synergies(sec_src["custom_synergies"])
                    if "custom_weights" in sec_src:
                        sec_src["custom_weights"] = normalize_custom_weights(sec_src["custom_weights"])
                    if "custom_curves" in sec_src:
                        sec_src["custom_curves"] = normalize_custom_curves(sec_src["custom_curves"])
                    if "custom_role_mods" in sec_src:
                        sec_src["custom_role_mods"] = normalize_custom_role_mods(sec_src["custom_role_mods"])
                    if "custom_role_weights" in sec_src:
                        sec_src["custom_role_weights"] = normalize_custom_role_weights(sec_src["custom_role_weights"])
                target.update(sec_src)
        if config.get("privacy", {}).get("exclude_hidden_from_ratings"):
            if isinstance(config.get("dwrs"), dict):
                config["dwrs"]["include_hidden_hg"] = False

    def unload_save(self) -> None:
        self._cancel_inflight_query()
        with self._lock:
            self._invalidate_db_sig()
            old_store = self._store
            self._store = None
            if old_store is not None:
                old_store.close()
            self._slab = None
            self._player_count = 0
            self.save_info = None
            with self._meta_lock:
                self.save_path = None
            self._loaded_source_key = None
            self.managed_club_uid = None
            self.managed_club_name = ""
            self.managed_club_nation_id = None
            self._clear_role_cache()
            self._clear_stats_season_cache_locked()
            self._clubs_save_extras = {}
            self._clubs_extras_key = ""
            if self._parallel is not None:
                self._parallel.release_idle_workers()
            _trim_working_set()

    @staticmethod
    def _build_engine(dwrs_cfg: dict[str, Any]) -> DwrsEngine:
        return DwrsEngine(
            LOGIC_DIR / "data" / "definitions_fm27.json",
            LOGIC_DIR / "data" / "harvestgreen-comparison.json",
            rating_mode=str(dwrs_cfg.get("rating_mode", "strict")),
            role_share=float(dwrs_cfg.get("role_share", 0.33)),
            gk_role_share=float(dwrs_cfg.get("gk_role_share", 0.20)),
            key_factor=float(dwrs_cfg.get("key_factor", 1.5)),
            preferable_factor=float(dwrs_cfg.get("preferable_factor", 1.2)),
            cutoff_pp=float(dwrs_cfg.get("cutoff_pp", 4.0)),
            include_hidden_hg=bool(dwrs_cfg.get("include_hidden_hg", True)),
            custom_weights=dwrs_cfg.get("custom_weights"),
            custom_curves=dwrs_cfg.get("custom_curves"),
            custom_role_mods=dwrs_cfg.get("custom_role_mods"),
            custom_role_weights=dwrs_cfg.get("custom_role_weights"),
            pos_familiarity_boost=float(dwrs_cfg.get("pos_familiarity_boost", 0.0)),
            pos_familiarity_scope=str(dwrs_cfg.get("pos_familiarity_scope", "both")),
            custom_role_familiarity=dwrs_cfg.get("custom_role_familiarity"),
            custom_synergies=dwrs_cfg.get("custom_synergies"),
        )

    def load_save(self, path: Path, *, include_stats: bool = True, _cancel_inflight: bool = True) -> None:
        if _cancel_inflight:
            self._cancel_inflight_query()
        with self._lock:
            p = Path(path).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"Save file not found: {p}")

            # Opening a user-exported SQLite .db file via isolated pipe into compact compressed RAM store (0 pymalloc bloat, 0 lock!)
            if p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                db_source_key = _source_key(p)
                if self._store is not None and self._loaded_source_key == db_source_key and self.save_path == p:
                    return
                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                env = dict(os.environ)
                env.pop("PYTHONDONTWRITEBYTECODE", None)
                py_cli = self._cli_python_executable()
                res = subprocess.run(
                    [str(py_cli), str(LOGIC_DIR / "save_importer.py"), "--db-pipe", str(p)],
                    capture_output=True,
                    env=env,
                    creationflags=flags,
                )
                if res.returncode == 0 and res.stdout:
                    try:
                        store = CompactPlayerStore.from_wire_bytes(res.stdout)
                    except Exception:
                        store = CompactPlayerStore.from_sqlite(p)
                else:
                    store = CompactPlayerStore.from_sqlite(p)
                store.meta["save_path"] = str(p)
                store.meta["stats_ready"] = "1"
                store.meta["full_stats_ready"] = "1"
                store.set_min_pos_rating(int(self.config["dwrs"].get("min_position_rating", 15)))
                old_store = self._store
                self._store = store
                if old_store is not None:
                    old_store.close()
                self._apply_cached_save_meta(p, db_source_key, store.meta)
                _trim_working_set()
                return

            source_key = _source_key(p)
            effective_mode = self.effective_save_parser_mode()
            loaded_parser = str(self._store.meta.get("parser_used") or "").strip().lower() if self._store is not None else ""
            if (
                self._store is not None
                and self._loaded_source_key == source_key
                and self.save_path == p
                and (not loaded_parser or loaded_parser == effective_mode)
                and (
                    not include_stats
                    or (
                        self._store.meta.get("stats_ready") == "1"
                        and self._store.meta.get("full_stats_ready", "1") == "1"
                    )
                )
            ):
                return

            use_isolated_worker = (
                isinstance(fmsave, _LazyFmsaveProxy)
                and fmsave.open is _LazyFmsaveProxy.open
                and "fmsave" not in sys.modules
            )
            if use_isolated_worker:
                self._invalidate_db_sig()
                self._slab = None
                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                env = dict(os.environ)
                env.pop("PYTHONDONTWRITEBYTECODE", None)
                py_cli = self._cli_python_executable()
                res = subprocess.run(
                    [
                        str(py_cli),
                        str(LOGIC_DIR / "save_importer.py"),
                        str(p),
                        "1" if include_stats else "0",
                        "--mem-pipe",
                        effective_mode,
                    ],
                    input=json.dumps(self.config).encode("utf-8"),
                    capture_output=True,
                    env=env,
                    creationflags=flags,
                )
                if res.returncode != 0:
                    err_raw = (res.stderr or res.stdout or b"Failed to import FM save").decode("utf-8", errors="replace").strip()
                    tail = err_raw.splitlines()[-1] if err_raw else "Failed to import FM save"
                    if "Save changed during import" in err_raw or "OSError:" in err_raw:
                        raise OSError(tail)
                    raise RuntimeError(tail)
                store = CompactPlayerStore.from_wire_bytes(res.stdout)
                store.set_min_pos_rating(int(self.config["dwrs"].get("min_position_rating", 15)))
                old_store = self._store
                self._store = store
                if old_store is not None:
                    old_store.close()
                self._apply_cached_save_meta(p, store.meta.get("source_key", source_key), store.meta)
                _trim_working_set()
                return

            store, info, count, managed_uid, club_name, nation_id, _used = _save_importer.import_save_to_compact_store(
                p,
                source_key,
                include_stats,
                self.config,
                reader=fmsave,
                parser_mode=effective_mode,
            )
            store.set_min_pos_rating(int(self.config["dwrs"].get("min_position_rating", 15)))
            self._invalidate_db_sig()
            old_store = self._store
            self._store = store
            if old_store is not None:
                old_store.close()
            self._slab = None
            self.save_info = info
            with self._meta_lock:
                self.save_path = p
            self._loaded_source_key = source_key
            self._player_count = count
            self.managed_club_uid = managed_uid
            self.managed_club_name = club_name
            self.managed_club_nation_id = nation_id
            self._clear_role_cache()
            self._clear_stats_season_cache_locked()
            self._clubs_save_extras = {}
            self._clubs_extras_key = ""
            _trim_working_set()

    def export_database(self, dest_path: Path) -> dict[str, Any]:
        """Export the active in-memory compressed database to any user-chosen .db file (isolated child, 0 GUI RAM spike)."""
        with self._lock:
            store = self._store
            if store is None or self.save_path is None:
                raise ValueError("No save is currently loaded to export.")
            dest = Path(dest_path).expanduser()
            if dest.suffix.lower() not in (".db", ".sqlite", ".sqlite3"):
                dest = dest.with_suffix(".db")
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            env = dict(os.environ)
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            py_cli = self._cli_python_executable()
            cfg_b = json.dumps(self.config, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            wire = store.to_wire_bytes()
            pipe_in = struct.pack("<I", len(cfg_b)) + cfg_b + wire
            del wire, cfg_b
            res = subprocess.run(
                [str(py_cli), str(LOGIC_DIR / "save_importer.py"), "--export-pipe", str(dest)],
                input=pipe_in,
                capture_output=True,
                env=env,
                creationflags=flags,
            )
            del pipe_in
            if res.returncode == 0 and res.stdout:
                try:
                    lines = res.stdout.decode("utf-8", errors="replace").strip().splitlines()
                    if lines:
                        out = json.loads(lines[-1])
                        _trim_working_set()
                        return out
                except Exception:
                    pass
            # Safe in-proc fallback if child subprocess failed
            saved = store.export_sqlite(dest, config=self.config)
            size_bytes = saved.stat().st_size if saved.is_file() else 0
            _trim_working_set()
            return {
                "ok": True,
                "path": str(saved),
                "name": saved.name,
                "player_count": store.count,
                "size_bytes": size_bytes,
            }

    def _apply_cached_save_meta(self, p: Path, source_key: str, cached: dict[str, str]) -> None:
        self._invalidate_db_sig()
        self._slab = None
        self._clear_role_cache()
        self._clear_stats_season_cache_locked()
        self._clubs_save_extras = {}
        self._clubs_extras_key = ""
        game_date = cached.get("game_date", "")
        parsed_gdate = None
        if game_date not in ("", "None"):
            try:
                parsed_gdate = dt.date.fromisoformat(str(game_date)[:10])
            except ValueError:
                parsed_gdate = None
        self.save_info = SimpleNamespace(
            game=cached.get("game", "FM27"),
            build=cached.get("build", ""),
            game_date=parsed_gdate,
        )
        with self._meta_lock:
            self.save_path = p
        self._loaded_source_key = source_key
        try:
            self._player_count = int(cached.get("player_count") or (self._store.count if self._store is not None else 0))
        except (TypeError, ValueError):
            self._player_count = self._store.count if self._store is not None else 0
        muid = cached.get("managed_club_uid", "")
        try:
            self.managed_club_uid = int(muid) if muid not in ("", "None") else None
        except (TypeError, ValueError):
            self.managed_club_uid = None
        self.managed_club_name = cached.get("managed_club_name", "")
        mnat = cached.get("managed_club_nation_id", "")
        try:
            self.managed_club_nation_id = int(mnat) if mnat not in ("", "None") else None
        except (TypeError, ValueError):
            self.managed_club_nation_id = None

    def _export_dirs(self) -> list[Path]:
        with self._meta_lock:
            cfg_snap = dict(self.config)
        return [resolve_exports_dir(cfg_snap)]

    def _scan_exports_uncached(self, dirs: list[Path] | None = None) -> list[dict[str, Any]]:
        seen_paths: set[str] = set()
        all_files: list[Path] = []
        for edir in (dirs if dirs is not None else self._export_dirs()):
            if edir.is_dir():
                try:
                    entries = list(edir.iterdir())
                except OSError:
                    continue
                for f in entries:
                    if f.is_file() and f.suffix.lower() in (".csv", ".html", ".htm"):
                        key = str(f.resolve()).lower()
                        if key not in seen_paths:
                            seen_paths.add(key)
                            all_files.append(f)
        out: list[dict[str, Any]] = []
        with_stat = []
        for f in all_files:
            try:
                st = f.stat()
                with_stat.append((f, int(st.st_mtime), int(st.st_size)))
            except OSError:
                continue
        for f, mtime, size in sorted(with_stat, key=lambda x: x[1], reverse=True):
            out.append({"name": f.name, "path": str(f), "mtime": mtime, "size": size})
        return out

    def set_on_exports_changed(self, callback: Callable[[], None] | None) -> None:
        self._on_exports_changed = callback

    def _refresh_exports_cache(self) -> tuple[list[dict[str, Any]], int]:
        changed = False
        dirs = self._export_dirs()
        with self._exp_cond:
            items = self._scan_exports_uncached(dirs)
            sig = tuple((e["path"], e["mtime"], e["size"]) for e in items)
            if sig != self._exp_sig:
                self._exp_cache = items
                self._exp_sig = sig
                self._exp_ver += 1
                self._exp_cond.notify_all()
                changed = True
            res = (list(self._exp_cache), self._exp_ver)
        if changed and callable(self._on_exports_changed):
            try:
                self._on_exports_changed()
            except Exception:
                pass
        return res

    def start_export_watcher(self) -> None:
        self._refresh_exports_cache()
        if self._exp_watcher is None:
            dirs = self._export_dirs()
            dirs[0].mkdir(parents=True, exist_ok=True)
            self._exp_watcher = _ExportDirWatcher(dirs, self._refresh_exports_cache)
            self._exp_watcher.start()

    def exports_version(self) -> int:
        with self._exp_cond:
            return self._exp_ver

    def wait_exports_change(self, since_ver: int, timeout: float = 25.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        with self._exp_cond:
            while self._exp_ver == since_ver and not self._exp_closing:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self._exp_cond.wait(timeout=rem)
            changed = self._exp_ver != since_ver and not self._exp_closing
            ver = self._exp_ver
        if changed:
            return {"changed": True, **self.exports_payload()}
        return {"changed": False, "exp_ver": ver}

    def _active_export_payload(self) -> dict[str, Any] | None:
        if self.active_export is None:
            return None
        return {
            "name": self.active_export.source_path.name,
            "uids": len(self.active_export.uids),
            "headers": self.active_export.headers,
            "paths": list(self.active_export_paths),
        }

    def exports_payload(self) -> dict[str, Any]:
        with self._meta_lock:
            active_exp = self._active_export_payload()
        exports, version = self._refresh_exports_cache()
        return {"exports": exports, "exp_ver": version, "active_export": active_exp}

    def list_saves(self) -> list[dict[str, Any]]:
        with self._meta_lock:
            cfg_snap = dict(self.config)
        games_dir = resolve_games_dir(cfg_snap)

        saves = []
        entries: list[tuple[float, int, Path]] = []
        seen: set[str] = set()
        search_specs: list[tuple[Path, tuple[str, ...]]] = []
        if EXPORTED_SAVES_DIR.is_dir():
            search_specs.append((EXPORTED_SAVES_DIR, ("*.db",)))
        if _LEGACY_EXPORTED_SAVES_DIR.is_dir():
            search_specs.append((_LEGACY_EXPORTED_SAVES_DIR, ("*.db",)))
        if games_dir.is_dir():
            search_specs.append((games_dir, ("*.fm", "*.db")))
        for folder, pats in search_specs:
            for pat in pats:
                for f in folder.glob(pat):
                    try:
                        key = os.path.normcase(str(f.resolve()))
                        if key in seen:
                            continue
                        seen.add(key)
                        st = f.stat()
                        entries.append((st.st_mtime, st.st_size, f))
                    except OSError:
                        continue
        entries.sort(key=lambda item: item[0], reverse=True)
        for mtime, size, f in entries:
            saves.append({"name": f.name, "path": str(f), "mtime": int(mtime), "size": int(size)})
        return saves

    def setup_payload(self) -> dict[str, Any]:
        with self._meta_lock:
            cfg_snap = copy.deepcopy(self.config)
        return probe_setup_status(cfg_snap)

    def save_setup_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            old_exports = resolve_exports_dir(self.config)
            old_facepack = str(self.config.get("facepack_dir") or "").strip()
            # Validate & create the target exports directory BEFORE mutating config or writing config.json.
            if "exports_dir" in payload:
                cand_exports_raw = clean_path_text(payload["exports_dir"]) or DEFAULT_EXPORTS_REL
            else:
                cand_exports_raw = clean_path_text(self.config.get("exports_dir")) or DEFAULT_EXPORTS_REL
            new_exports = resolve_app_path(cand_exports_raw, DEFAULT_EXPORTS_REL)
            new_exports.mkdir(parents=True, exist_ok=True)

            disk = core_analyze.load_config(CONFIG_PATH)
            with self._meta_lock:
                for key in ("games_dir", "exports_dir", "fm_game_dir", "bepinex_hotkey", "facepack_dir"):
                    if key in payload:
                        val = str(payload[key] or "").strip() if key == "bepinex_hotkey" else clean_path_text(payload[key])
                        if key == "exports_dir" and not val:
                            val = DEFAULT_EXPORTS_REL
                        if key == "bepinex_hotkey" and not val:
                            val = "F8"
                        if key == "fm_game_dir" and val:
                            norm_fm = normalize_fm_game_dir(val)
                            if norm_fm is not None and norm_fm != resolve_app_path(val):
                                val = str(norm_fm)
                        self.config[key] = val
                        disk[key] = val
                if isinstance(payload.get("ui"), dict):
                    self._merge_settings_dict(self.config, {"ui": payload["ui"]})
                    disk["ui"] = self.config["ui"]
                if "save_parser_mode" in payload:
                    pm = str(payload["save_parser_mode"] or "rust").strip().lower()
                    if pm in ("rust", "python"):
                        self.config["save_parser_mode"] = pm
                        self.config["save_parser_auto_switched"] = False
                        self.config["save_parser_auto_reason"] = ""
                        disk["save_parser_mode"] = pm
                        disk["save_parser_auto_switched"] = False
                        disk["save_parser_auto_reason"] = ""
                if "initialized" in payload:
                    init_val = bool(payload["initialized"])
                    self.config["initialized"] = init_val
                    disk["initialized"] = init_val
            _write_json(CONFIG_PATH, disk)
            if str(self.config.get("facepack_dir") or "").strip() != old_facepack:
                self._facepack.clear()

            if payload.get("auto_install_view"):
                try:
                    gdir = resolve_games_dir(self.config)
                    if gdir.is_dir() or gdir.parent.is_dir():
                        install_uid_view(self.config)
                except OSError:
                    pass
            if self._exp_watcher is not None and new_exports != old_exports:
                self._exp_watcher.stop()
                self._exp_watcher = _ExportDirWatcher([new_exports], self._refresh_exports_cache)
                self._exp_watcher.start()
            self._refresh_exports_cache()
            return {"setup": self.setup_payload(), "state": self.status_payload()}

    def write_bepinex_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            raw_game = clean_path_text(payload.get("fm_game_dir") or self.config.get("fm_game_dir"))
            if not raw_game:
                raise ValueError("Please select your Football Manager 27 game folder first.")
            raw_exports = clean_path_text(payload.get("exports_dir") or self.config.get("exports_dir")) or DEFAULT_EXPORTS_REL
            hotkey = str(payload.get("hotkey") or self.config.get("bepinex_hotkey") or "F8").strip() or "F8"
            fm_dir = normalize_fm_game_dir(raw_game) or resolve_app_path(raw_game)
            if fm_dir != resolve_app_path(raw_game):
                raw_game = str(fm_dir)
            exp_dir = resolve_app_path(raw_exports, DEFAULT_EXPORTS_REL)
            cfg_path = write_bepinex_cfg(fm_dir, exp_dir, hotkey=hotkey)

            old_exports = resolve_exports_dir(self.config)
            disk = core_analyze.load_config(CONFIG_PATH)
            with self._meta_lock:
                self.config["fm_game_dir"] = raw_game
                self.config["exports_dir"] = raw_exports
                self.config["bepinex_hotkey"] = hotkey
            disk["fm_game_dir"] = raw_game
            disk["exports_dir"] = raw_exports
            disk["bepinex_hotkey"] = hotkey
            _write_json(CONFIG_PATH, disk)
            new_exports = resolve_exports_dir(self.config)
            if self._exp_watcher is not None and new_exports != old_exports:
                self._exp_watcher.stop()
                self._exp_watcher = _ExportDirWatcher([new_exports], self._refresh_exports_cache)
                self._exp_watcher.start()
                self._refresh_exports_cache()
            return {"ok": True, "cfg_path": str(cfg_path), "setup": self.setup_payload()}

    def auto_install_bepinex(
        self,
        payload: dict[str, Any],
        *,
        on_progress: Any = None,
    ) -> dict[str, Any]:
        with self._meta_lock:
            cfg_snap = copy.deepcopy(self.config)
        raw_game = clean_path_text(payload.get("fm_game_dir") or cfg_snap.get("fm_game_dir"))
        if not raw_game:
            detected = detect_fm_game_dir()
            if detected is not None:
                raw_game = str(detected)
        if not raw_game:
            raise ValueError("Please select your Football Manager 27 installation folder first.")
        raw_exports = clean_path_text(payload.get("exports_dir") or cfg_snap.get("exports_dir")) or DEFAULT_EXPORTS_REL
        raw_games = clean_path_text(payload.get("games_dir") or cfg_snap.get("games_dir"))
        hotkey = str(payload.get("hotkey") or cfg_snap.get("bepinex_hotkey") or "F8").strip() or "F8"
        force_full = bool(payload.get("force_full", False))
        if raw_games:
            cfg_snap["games_dir"] = raw_games
        cfg_snap["exports_dir"] = raw_exports
        fm_dir = normalize_fm_game_dir(raw_game) or resolve_app_path(raw_game)
        if fm_dir != resolve_app_path(raw_game):
            raw_game = str(fm_dir)
        exp_dir = resolve_app_path(raw_exports, DEFAULT_EXPORTS_REL)

        # Install bundled components outside self._lock so UI and queries stay responsive.
        res = auto_install_bepinex(
            fm_dir,
            exp_dir,
            cfg=cfg_snap,
            hotkey=hotkey,
            force_full=force_full,
            install_view=True,
            on_progress=on_progress,
        )

        with self._lock:
            old_exports = resolve_exports_dir(self.config)
            disk = core_analyze.load_config(CONFIG_PATH)
            with self._meta_lock:
                self.config["fm_game_dir"] = raw_game
                self.config["exports_dir"] = raw_exports
                self.config["bepinex_hotkey"] = hotkey
                if raw_games:
                    self.config["games_dir"] = raw_games
            disk["fm_game_dir"] = raw_game
            disk["exports_dir"] = raw_exports
            disk["bepinex_hotkey"] = hotkey
            if raw_games:
                disk["games_dir"] = raw_games
            _write_json(CONFIG_PATH, disk)
            new_exports = resolve_exports_dir(self.config)
            if self._exp_watcher is not None and new_exports != old_exports:
                self._exp_watcher.stop()
                self._exp_watcher = _ExportDirWatcher([new_exports], self._refresh_exports_cache)
                self._exp_watcher.start()
                self._refresh_exports_cache()
            return {**res, "setup": self.setup_payload()}

    def saves_payload(self) -> dict[str, Any]:
        return {"saves": self.list_saves()}

    def list_available_files(self) -> dict[str, list[dict[str, Any]]]:
        saves = self.list_saves()
        exports, _ = self._refresh_exports_cache()
        return {"saves": saves, "exports": exports}

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            changes = FORMULA_DEFAULTS if payload.get("reset") else payload
            updated = copy.deepcopy(self.config)
            self._merge_settings_dict(updated, changes)
            engine = self.engine if updated["dwrs"] == self.config["dwrs"] else self._build_engine(updated["dwrs"])
            if payload.get("persist"):
                profile = payload.get("profile")
                if profile is not None and profile != self.active_profile:
                    raise ValueError("The active profile changed. Reload the analyzer page and try again.")
                path = _profile_path(profile) if profile else CONFIG_PATH
                if profile:
                    try:
                        raw_prof = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
                        disk = raw_prof if isinstance(raw_prof, dict) else {}
                    except Exception:
                        disk = {}
                    # Keep profile JSON free of global-only machine/path keys so they never shadow config.json
                    for gkey in (
                        "initialized", "save_path", "exports_dir", "games_dir", "fm_game_dir",
                        "facepack_dir", "bepinex_hotkey", "save_parser_mode",
                        "save_parser_auto_switched", "save_parser_auto_reason",
                        "default_profile", "drawer_wage_period",
                        "stats_client_id",
                    ):
                        disk.pop(gkey, None)
                    # Older profiles may omit formula sections. Save their effective values.
                    for section in FORMULA_DEFAULTS:
                        if section in changes:
                            disk[section] = updated[section]
                    if isinstance(changes.get("ui"), dict):
                        disk["ui"] = updated.get("ui", dict(UI_THEME_DEFAULTS))
                    if isinstance(changes.get("privacy"), dict):
                        disk["privacy"] = updated.get("privacy", copy.deepcopy(PRIVACY_DEFAULTS))
                    if "currency" in changes and updated.get("currency"):
                        disk["currency"] = updated["currency"]
                    if "eur_per_gbp" in changes and updated.get("eur_per_gbp"):
                        disk["eur_per_gbp"] = updated["eur_per_gbp"]
                else:
                    disk = core_analyze.load_config(path)
                    self._merge_settings_dict(disk, changes)
                _write_json(path, disk)
                if profile and "save_parser_mode" in changes:
                    global_disk = core_analyze.load_config(CONFIG_PATH)
                    global_disk["save_parser_mode"] = updated.get("save_parser_mode", "rust")
                    global_disk["save_parser_auto_switched"] = bool(updated.get("save_parser_auto_switched", False))
                    global_disk["save_parser_auto_reason"] = str(updated.get("save_parser_auto_reason") or "")
                    _write_json(CONFIG_PATH, global_disk)
            if updated["dwrs"] != self.config["dwrs"] or updated["development"] != self.config["development"]:
                self._clear_role_cache()
                if self._store is not None:
                    self._store.release_stats_cache()
                    self._store.release_clubs_cache()
                with self._adv_stats_lock:
                    self._adv_stats_cache = None
                    self._adv_stats_key = ""
            with self._meta_lock:
                self.config, self.engine = updated, engine
            if self._store is not None:
                self._store.set_min_pos_rating(int(updated["dwrs"].get("min_position_rating", 15)))
            return self.status_payload()

    def get_drawer_wage_period(self) -> str:
        val = str(self.config.get("drawer_wage_period") or "yearly").strip().lower()
        return val if val in ("weekly", "monthly", "yearly") else "yearly"

    def set_drawer_wage_period(self, period: str) -> str:
        clean = str(period or "yearly").strip().lower()
        if clean not in ("weekly", "monthly", "yearly"):
            clean = "yearly"
        with self._lock:
            with self._meta_lock:
                self.config["drawer_wage_period"] = clean
            disk = core_analyze.load_config(CONFIG_PATH)
            disk["drawer_wage_period"] = clean
            _write_json(CONFIG_PATH, disk)
        return clean

    def remember_view(self, payload: dict) -> None:
        with self._lock:
            client, rev = str(payload["client"]), int(payload["revision"])
            if rev <= self._view_revisions.get(client, -1):
                return
            view = _view_fields(payload["view"])
            if not isinstance(view.get("visible"), list) or not view["visible"]:
                raise ValueError("A saved view needs at least one column")
            disk = core_analyze.load_config(CONFIG_PATH)
            if view != disk.get("last_view"):
                disk["last_view"] = view
                _write_json(CONFIG_PATH, disk)
            self.active_view = view
            self._view_revisions[client] = rev

    def _persist_default_profile(self, name: str) -> None:
        disk = core_analyze.load_config(CONFIG_PATH)
        disk["default_profile"] = name
        _write_json(CONFIG_PATH, disk)
        with self._meta_lock:
            self.config["default_profile"] = name

    def list_profiles(self) -> list[dict[str, Any]]:
        PROFILES_DIR.mkdir(parents=True, exist_ok=True)
        def_name = str(self.config.get("default_profile", "")).strip()
        out: list[dict[str, Any]] = []
        for f in sorted(PROFILES_DIR.glob("*.json"), key=lambda x: x.stem.lower()):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                cols = len(data.get("visible", [])) if isinstance(data, dict) else 0
                cur = str(data.get("currency", "EUR")) if isinstance(data, dict) else "EUR"
                rs = data.get("dwrs", {}).get("role_share", "") if isinstance(data, dict) else ""
            except Exception:
                cols, cur, rs = 0, "EUR", ""
            try:
                mtime = int(f.stat().st_mtime)
            except OSError:
                continue
            out.append(
                {
                    "name": f.stem,
                    "mtime": mtime,
                    "cols": cols,
                    "currency": cur,
                    "role_share": rs,
                    "auto_load": f.stem == def_name,
                }
            )
        return out

    def save_profile(self, raw_name: str, data: dict[str, Any], *, overwrite: bool = False) -> dict[str, Any]:
        with self._lock:
            safe = _safe_profile_name(raw_name)
            target = _profile_path(safe)
            if target.exists() and not overwrite:
                return {"ok": False, "exists": True, "name": safe, "error": f"Profile '{safe}' already exists."}
            clean = _strip_session_choices(data)
            clean["profile_name"] = safe
            # Save full effective formula settings, including config-only fields.
            for key in FORMULA_DEFAULTS:
                clean[key] = {**self.config[key], **clean.get(key, {})}
            clean["privacy"] = _normalize_privacy_config(clean.get("privacy", self.config.get("privacy")))
            clean["ui"] = copy.deepcopy(
                clean.get("ui") if isinstance(clean.get("ui"), dict) else self.config.get("ui", UI_THEME_DEFAULTS)
            )
            for key in ("currency", "eur_per_gbp"):
                clean.setdefault(key, self.config[key])
            _write_json(target, clean)
            self._activate_profile(safe, clean)
            return {"ok": True, "name": safe, "profiles": self.list_profiles(), "state": self.status_payload()}

    def load_profile(self, raw_name: str) -> dict[str, Any]:
        with self._lock:
            safe = _safe_profile_name(raw_name)
            target = _profile_path(safe)
            if not target.is_file():
                raise FileNotFoundError(f"Profile '{safe}' not found")
            raw_data = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw_data, dict):
                raise ValueError("Corrupt profile file")
            data = _strip_session_choices(raw_data)
            self._activate_profile(safe, data)
            return {"ok": True, "name": safe, "profile": data, "state": self.status_payload()}

    def _activate_profile(self, name: str, data: dict) -> None:
        # Legacy profiles omitted settings with no UI control.
        updated = core_analyze.load_config(CONFIG_PATH)
        updated.pop("last_view", None)
        cleaned = _strip_session_choices(data)
        self._merge_settings_dict(updated, cleaned)
        engine = self.engine if self.config["dwrs"] == updated["dwrs"] else self._build_engine(updated["dwrs"])
        if updated["dwrs"] != self.config["dwrs"] or updated["development"] != self.config["development"]:
            self._clear_role_cache()
            if self._store is not None:
                self._store.release_stats_cache()
                self._store.release_clubs_cache()
            with self._adv_stats_lock:
                self._adv_stats_cache = None
                self._adv_stats_key = ""
        with self._meta_lock:
            self.config, self.engine = updated, engine
        if self._store is not None:
            self._store.set_min_pos_rating(int(updated["dwrs"].get("min_position_rating", 15)))
        self.active_view = _view_fields(cleaned)
        self.active_profile = name

    def rename_profile(self, old_raw: str, new_raw: str, *, overwrite: bool = False) -> dict[str, Any]:
        with self._lock:
            old_safe = _safe_profile_name(old_raw)
            new_safe = _safe_profile_name(new_raw)
            src = _profile_path(old_safe)
            dst = _profile_path(new_safe)
            if not src.is_file():
                raise FileNotFoundError(f"Profile '{old_safe}' not found")
            if old_safe == new_safe:
                return {"ok": True, "name": new_safe, "profiles": self.list_profiles(), "default_profile": self.config.get("default_profile", "")}
            is_case_only = old_safe.lower() == new_safe.lower()
            if dst.exists() and not is_case_only and not overwrite:
                return {"ok": False, "exists": True, "name": new_safe, "error": f"Profile '{new_safe}' already exists."}
            data = json.loads(src.read_text(encoding="utf-8"))
            if is_case_only:
                tmp_path = src.parent / f".{old_safe}.{uuid.uuid4().hex[:8]}.rename_tmp"
                src.replace(tmp_path)
                dst_exact = PROFILES_DIR / f"{new_safe}.json"
                if isinstance(data, dict):
                    data["profile_name"] = new_safe
                    _write_json(dst_exact, data)
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                else:
                    tmp_path.replace(dst_exact)
            else:
                if isinstance(data, dict):
                    data["profile_name"] = new_safe
                    _write_json(dst, data)
                else:
                    src.replace(dst)
                try:
                    if dst.exists() and src.exists() and not os.path.samefile(src, dst):
                        src.unlink()
                except OSError:
                    pass
            if self.active_profile == old_safe:
                self.active_profile = new_safe
            if str(self.config.get("default_profile", "")).strip() == old_safe:
                self._persist_default_profile(new_safe)
            return {
                "ok": True,
                "name": new_safe,
                "default_profile": self.config.get("default_profile", ""),
                "profiles": self.list_profiles(),
            }

    def delete_profile(self, raw_name: str) -> dict[str, Any]:
        with self._lock:
            safe = _safe_profile_name(raw_name)
            target = _profile_path(safe)
            if target.is_file():
                target.unlink()
            if self.active_profile == safe:
                self.active_profile = ""
            if str(self.config.get("default_profile", "")).strip() == safe:
                self._persist_default_profile("")
            return {
                "ok": True,
                "deleted": safe,
                "default_profile": self.config.get("default_profile", ""),
                "profiles": self.list_profiles(),
            }

    def set_default_profile(self, raw_name: str | None) -> dict[str, Any]:
        with self._lock:
            val = str(raw_name or "").strip()
            if not val:
                self._persist_default_profile("")
            else:
                safe = _safe_profile_name(val)
                target = _profile_path(safe)
                if not target.is_file():
                    raise FileNotFoundError(f"Profile '{safe}' not found")
                self._persist_default_profile(safe)
            return {
                "ok": True,
                "default_profile": self.config.get("default_profile", ""),
                "profiles": self.list_profiles(),
            }

    def set_export_path(self, path_str: str | None) -> dict[str, Any]:
        return self.set_export_paths([path_str] if path_str else [])

    def set_export_paths(self, path_strs: list[str] | None) -> dict[str, Any]:
        with self._lock:
            cleaned = [str(p).strip() for p in (path_strs or []) if str(p or "").strip()]
            paths = [str(Path(p).expanduser()) for p in cleaned]
            loaded_exp = self._load_export_paths(paths)
            with self._meta_lock:
                self.active_export = loaded_exp
                self.active_export_paths = paths
            return self.status_payload()

    @staticmethod
    def _load_export_paths(paths: list[str]) -> ExportedFilter | None:
        if not paths:
            return None
        loaded = [load_export(Path(p)) for p in paths]
        label = f"Merged {len(loaded)} files" if len(loaded) > 1 else None
        return merge_exports(loaded, label=label)

    def delete_export_csv(self, path: str) -> dict[str, Any]:
        with self._lock:
            # Only unlink an entry supplied by the export directory listing.
            entries = self._scan_exports_uncached()
            target = next((Path(e["path"]) for e in entries if e["path"] == path), None)
            if target is None or target.suffix.lower() != ".csv":
                raise ValueError("Choose a CSV file currently listed in Import CSV.")
            remaining = [p for p in self.active_export_paths if Path(p).absolute() != target.absolute()]
            active_changed = len(remaining) != len(self.active_export_paths)
            if active_changed:
                # A failed reload or unlink must leave the active filter intact.
                replacement = self._load_export_paths(remaining)
            target.unlink()
            if active_changed:
                with self._meta_lock:
                    self.active_export = replacement
                    self.active_export_paths = remaining
            return {"active_changed": active_changed, **self.exports_payload()}

    def set_export_upload(self, filename: str, text: str) -> dict[str, Any]:
        return self.set_export_uploads([(filename, text)])

    def set_export_uploads(self, items: list[tuple[str, str]]) -> dict[str, Any]:
        with self._lock:
            if not items:
                with self._meta_lock:
                    self.active_export = None
                    self.active_export_paths = []
            else:
                loaded = [parse_export_text(text, Path(fn).suffix or ".csv", fn) for fn, text in items]
                label = f"Merged {len(loaded)} uploaded files" if len(loaded) > 1 else None
                merged = merge_exports(loaded, label=label)
                with self._meta_lock:
                    self.active_export = merged
                    self.active_export_paths = []
            return self.status_payload()

    def _read_default_profile_data(self) -> dict[str, Any] | None:
        def_name = str(self.config.get("default_profile", "")).strip()
        if not def_name:
            return None
        try:
            p = _profile_path(def_name)
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return _strip_session_choices(data)
        except Exception:
            pass
        return None

    def list_weighing_presets(self) -> list[dict[str, Any]]:
        EXPORTED_WEIGHINGS_DIR.mkdir(parents=True, exist_ok=True)
        out: list[dict[str, Any]] = []
        files_with_mt: list[tuple[float, Path]] = []
        for f in EXPORTED_WEIGHINGS_DIR.glob("*.json"):
            try:
                files_with_mt.append((f.stat().st_mtime, f))
            except OSError:
                continue
        files_with_mt.sort(key=lambda t: t[0], reverse=True)
        for _mt, f in files_with_mt:
            try:
                st = f.stat()
                raw = json.loads(f.read_text(encoding="utf-8"))
                dwrs_d = raw.get("dwrs", {}) if isinstance(raw, dict) else {}
                dev_d = raw.get("development", {}) if isinstance(raw, dict) else {}
                cw = dwrs_d.get("custom_weights", {}) if isinstance(dwrs_d, dict) else {}
                cc = dwrs_d.get("custom_curves", {}) if isinstance(dwrs_d, dict) else {}
                cm = dwrs_d.get("custom_role_mods", {}) if isinstance(dwrs_d, dict) else {}
                crw = dwrs_d.get("custom_role_weights", {}) if isinstance(dwrs_d, dict) else {}
                w_cnt = sum(len(v) for v in cw.values() if isinstance(v, dict)) if isinstance(cw, dict) else 0
                c_cnt = sum(len(v) for v in cc.values() if isinstance(v, dict)) if isinstance(cc, dict) else 0
                m_cnt = sum(len(v) for v in cm.values() if isinstance(v, dict)) if isinstance(cm, dict) else 0
                rw_cnt = len(crw) if isinstance(crw, dict) else 0
                out.append({
                    "name": f.stem,
                    "filename": f.name,
                    "path": str(f),
                    "mtime": int(st.st_mtime),
                    "size": int(st.st_size),
                    "rating_mode": str(dwrs_d.get("rating_mode", "strict")) if isinstance(dwrs_d, dict) else "strict",
                    "dev_mode": str(dev_d.get("dev_mode", "empirical")) if isinstance(dev_d, dict) else "empirical",
                    "custom_weights_count": w_cnt,
                    "custom_curves_count": c_cnt,
                    "custom_role_mods_count": m_cnt,
                    "custom_role_weights_count": rw_cnt,
                })
            except Exception:
                continue
        return out

    def weighings_payload(self) -> dict[str, Any]:
        return {
            "folder": str(EXPORTED_WEIGHINGS_DIR.resolve()),
            "presets": self.list_weighing_presets(),
        }

    def export_weighing_preset(
        self,
        raw_name: str,
        payload: dict[str, Any] | None = None,
        *,
        overwrite: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            safe = _safe_profile_name(raw_name)
            target = _weighing_preset_path(safe)
            if target.exists() and not overwrite:
                return {"ok": False, "exists": True, "name": safe, "error": f"Weighing preset '{safe}' already exists."}
            src = payload if isinstance(payload, dict) else {}
            dwrs_out = copy.deepcopy(self.config["dwrs"])
            dev_out = copy.deepcopy(self.config["development"])
            if isinstance(src.get("dwrs"), dict):
                dwrs_out.update(src["dwrs"])
                dwrs_out["pos_familiarity_boost"] = normalize_pos_familiarity_boost(dwrs_out.get("pos_familiarity_boost", 0.0))
                dwrs_out["pos_familiarity_scope"] = normalize_pos_familiarity_scope(dwrs_out.get("pos_familiarity_scope", "both"))
                dwrs_out["custom_role_familiarity"] = normalize_custom_role_familiarity(dwrs_out.get("custom_role_familiarity"))
                dwrs_out["custom_synergies"] = normalize_custom_synergies(dwrs_out.get("custom_synergies"))
                dwrs_out["custom_weights"] = normalize_custom_weights(dwrs_out.get("custom_weights"))
                dwrs_out["custom_curves"] = normalize_custom_curves(dwrs_out.get("custom_curves"))
                dwrs_out["custom_role_mods"] = normalize_custom_role_mods(dwrs_out.get("custom_role_mods"))
                dwrs_out["custom_role_weights"] = normalize_custom_role_weights(dwrs_out.get("custom_role_weights"))
            if isinstance(src.get("development"), dict):
                dev_out.update(src["development"])
            bundle = {
                "format": "fmpy27_weighings_v1",
                "name": safe,
                "exported_at": dt.datetime.now().isoformat(timespec="seconds"),
                "dwrs": dwrs_out,
                "development": dev_out,
            }
            _write_json(target, bundle)
            return {
                "ok": True,
                "name": safe,
                "path": str(target),
                "weighings": self.weighings_payload(),
                "quick_filters": self.list_quick_filters(),
            }

    def import_weighing_preset(
        self,
        raw_name: str = "",
        *,
        raw_data: dict[str, Any] | None = None,
        save_copy_as: str = "",
        persist: bool = True,
        profile: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if isinstance(raw_data, dict) and ("dwrs" in raw_data or "development" in raw_data):
                data = raw_data
                label = save_copy_as.strip() or str(raw_data.get("name") or raw_name or "Imported").strip()
                if save_copy_as.strip():
                    clean_copy: dict[str, Any] = {}
                    if isinstance(data.get("dwrs"), dict):
                        clean_copy["dwrs"] = {**FORMULA_DEFAULTS["dwrs"], **data["dwrs"]}
                    else:
                        clean_copy["dwrs"] = copy.deepcopy(FORMULA_DEFAULTS["dwrs"])
                    if isinstance(data.get("development"), dict):
                        clean_copy["development"] = {**FORMULA_DEFAULTS["development"], **data["development"]}
                    else:
                        clean_copy["development"] = copy.deepcopy(FORMULA_DEFAULTS["development"])
                    self.export_weighing_preset(save_copy_as.strip(), clean_copy, overwrite=True)
            else:
                safe = _safe_profile_name(raw_name)
                target = _weighing_preset_path(safe)
                if not target.is_file():
                    raise FileNotFoundError(f"Weighing preset '{safe}' not found in exports/weighings")
                data = json.loads(target.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or ("dwrs" not in data and "development" not in data):
                    raise ValueError("Invalid weighing preset JSON file (missing dwrs/development sections)")
                label = safe

            update_payload: dict[str, Any] = {"persist": persist}
            if profile is not None:
                update_payload["profile"] = profile
            if isinstance(data.get("dwrs"), dict):
                dwrs_clean = {**FORMULA_DEFAULTS["dwrs"], **data["dwrs"]}
                dwrs_clean["pos_familiarity_boost"] = normalize_pos_familiarity_boost(dwrs_clean.get("pos_familiarity_boost", 0.0))
                dwrs_clean["pos_familiarity_scope"] = normalize_pos_familiarity_scope(dwrs_clean.get("pos_familiarity_scope", "both"))
                dwrs_clean["custom_role_familiarity"] = normalize_custom_role_familiarity(dwrs_clean.get("custom_role_familiarity"))
                dwrs_clean["custom_synergies"] = normalize_custom_synergies(dwrs_clean.get("custom_synergies"))
                dwrs_clean["custom_weights"] = normalize_custom_weights(dwrs_clean.get("custom_weights"))
                dwrs_clean["custom_curves"] = normalize_custom_curves(dwrs_clean.get("custom_curves"))
                dwrs_clean["custom_role_mods"] = normalize_custom_role_mods(dwrs_clean.get("custom_role_mods"))
                dwrs_clean["custom_role_weights"] = normalize_custom_role_weights(dwrs_clean.get("custom_role_weights"))
                update_payload["dwrs"] = dwrs_clean
            if isinstance(data.get("development"), dict):
                update_payload["development"] = {**FORMULA_DEFAULTS["development"], **data["development"]}

            new_state = self.update_config(update_payload)
            return {
                "ok": True,
                "name": label,
                "state": new_state,
                "weighings": self.weighings_payload(),
                "quick_filters": self.list_quick_filters(),
            }

    def delete_weighing_preset(self, raw_name: str) -> dict[str, Any]:
        with self._lock:
            safe = _safe_profile_name(raw_name)
            target = _weighing_preset_path(safe)
            if target.is_file():
                target.unlink()
            return {"ok": True, "deleted": safe, "weighings": self.weighings_payload()}

    @staticmethod
    def _qf_bound_text(val: Any) -> str:
        if val is None or isinstance(val, bool):
            return ""
        if isinstance(val, float):
            if not math.isfinite(val):
                return ""
            return str(val).strip()
        if isinstance(val, (int, str)):
            return str(val).strip()
        return ""

    @staticmethod
    def _qf_is_parseable_stat_bound(raw: str, stat_key: str, *, is_pct: bool) -> bool:
        s = str(raw or "").strip()
        if not s:
            return False
        if not is_pct:
            try:
                import stats_engine as _se
                sd = _se.STAT_BY_KEY.get(stat_key)
                if sd is not None and sd.fmt == "money":
                    from qt_ui.columns import parse_money_bound
                    return parse_money_bound(s, "EUR", 1.18) is not None
            except Exception:
                pass
        s = s.replace(" ", "").replace("\u00a0", "").replace("\u2212", "-")
        if s.endswith("%"):
            s = s[:-1].strip()
        if is_pct and len(s) > 2 and s[-2:].lower() in ("st", "nd", "rd", "th"):
            s = s[:-2].strip()
        if "," in s:
            if "." in s:
                if s.rfind(",") > s.rfind("."):
                    s = s.replace(".", "").replace(",", ".")
                else:
                    s = s.replace(",", "")
            else:
                parts = s.split(",")
                p0 = parts[0].lstrip("+-")
                if len(parts) >= 2 and p0.isascii() and p0.isdigit() and p0 != "0" and 1 <= len(p0) <= 3 and all(len(p) == 3 and p.isascii() and p.isdigit() for p in parts[1:]):
                    s = "".join(parts)
                else:
                    s = s.replace(",", ".")
        elif s.count(".") > 1:
            parts = s.split(".")
            p0 = parts[0].lstrip("+-")
            if p0.isascii() and p0.isdigit() and p0 != "0" and 1 <= len(p0) <= 3 and all(len(p) == 3 and p.isascii() and p.isdigit() for p in parts[1:]):
                s = "".join(parts)
        try:
            fv = float(s)
            return math.isfinite(fv)
        except ValueError:
            return False

    @classmethod
    def _sanitize_adv_filters(cls, raw_adv: Any) -> dict[str, Any]:
        if not isinstance(raw_adv, dict):
            return {}
        out: dict[str, Any] = {}
        for k, v in raw_adv.items():
            ks = str(k or "").strip()
            if not ks or v is None:
                continue
            if isinstance(v, bool):
                if v:
                    out[ks] = True
            elif isinstance(v, (int, float)):
                if isinstance(v, float) and not math.isfinite(v):
                    continue
                if v != 0:
                    out[ks] = v
            elif isinstance(v, str):
                sv = v.strip()
                if not sv:
                    continue
                if ks in ("free_transfer", "on_loan", "exclude_loan", "eu_only", "non_eu_only", "hg_nat", "hg_club", "has_clause", "no_clause"):
                    if sv.lower() in ("1", "true", "yes", "on"):
                        out[ks] = True
                else:
                    out[ks] = sv
            elif isinstance(v, list):
                cleaned_l = [x for x in v if x is not None and str(x).strip()]
                if cleaned_l:
                    out[ks] = cleaned_l
            elif isinstance(v, dict):
                if v:
                    out[ks] = v
        return out

    @classmethod
    def _count_qf_field_pairs(cls, fields: dict[str, Any]) -> int:
        bases: set[str] = set()
        for fk, val in fields.items():
            if not cls._qf_bound_text(val):
                continue
            k = str(fk)
            if k.endswith("_min") or k.endswith("_max") or k.endswith(":min") or k.endswith(":max"):
                bases.add(k[:-4])
            elif len(k) > 3 and (k.endswith("Min") or k.endswith("Max")) and k[-4].islower():
                bases.add(k[:-3])
            else:
                bases.add(k)
        return len(bases)

    def list_quick_filters(self) -> list[dict[str, Any]]:
        QUICK_FILTERS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            import stats_engine as _se
            valid_stat_keys: set[str] | None = set(_se.STAT_BY_KEY.keys())
        except Exception:
            valid_stat_keys = None
        out: list[dict[str, Any]] = []
        for f in sorted(QUICK_FILTERS_DIR.glob("*.json"), key=lambda x: x.stem.lower()):
            try:
                st = f.stat()
                raw = json.loads(f.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    continue
                fields = raw.get("fields")
                fields = fields if isinstance(fields, dict) else {}
                adv = self._sanitize_adv_filters(raw.get("adv_filters"))
                st_raw = raw.get("stat_filters")
                st_raw = st_raw if isinstance(st_raw, dict) else {}
                st_pct = raw.get("stat_pct_filters")
                st_pct = st_pct if isinstance(st_pct, dict) else {}
                club_txt = str(raw.get("club_text") or "").strip()
                nat_codes = raw.get("nation_codes")
                scope_v = str(raw.get("scope") or "").strip()
                pos_v = str(raw.get("pos") or "").strip()
                src_tab = str(raw.get("source_tab") or "").strip().lower()
                if src_tab == "stats":
                    ign_genders = ("all", "")
                elif src_tab == "players":
                    ign_genders = ("exclude_women", "")
                else:
                    ign_genders = ("exclude_women", "all", "")
                raw_st_cnt = 0
                for sk, spec in st_raw.items():
                    if not isinstance(spec, dict):
                        continue
                    if valid_stat_keys is not None and sk not in valid_stat_keys:
                        continue
                    lo_s = self._qf_bound_text(spec.get("min"))
                    hi_s = self._qf_bound_text(spec.get("max"))
                    if (lo_s and self._qf_is_parseable_stat_bound(lo_s, str(sk), is_pct=False)) or (
                        hi_s and self._qf_is_parseable_stat_bound(hi_s, str(sk), is_pct=False)
                    ):
                        raw_st_cnt += 1
                pct_st_cnt = 0
                for sk, spec in st_pct.items():
                    if not isinstance(spec, dict):
                        continue
                    if valid_stat_keys is not None and sk not in valid_stat_keys:
                        continue
                    lo_s = self._qf_bound_text(spec.get("min"))
                    hi_s = self._qf_bound_text(spec.get("max"))
                    if (lo_s and self._qf_is_parseable_stat_bound(lo_s, str(sk), is_pct=True)) or (
                        hi_s and self._qf_is_parseable_stat_bound(hi_s, str(sk), is_pct=True)
                    ):
                        pct_st_cnt += 1
                has_valid_pos = bool(pos_v and core_analyze.parse_position_specs(pos_v))
                is_stats_preset = (
                    src_tab == "stats"
                    or bool(st_raw)
                    or bool(st_pct)
                    or bool(club_txt)
                    or (isinstance(nat_codes, list) and any(str(x or "").strip() for x in nat_codes))
                )
                rule_count = (
                    self._count_qf_field_pairs(fields)
                    + sum(
                        1 for k, v in adv.items()
                        if v and not (k == "gender_mode" and str(v) in ign_genders) and k != "skill_mode"
                    )
                    + raw_st_cnt
                    + pct_st_cnt
                    + (1 if (is_stats_preset and scope_v == "my_club") else 0)
                    + (1 if (is_stats_preset and has_valid_pos) else 0)
                    + (1 if club_txt else 0)
                    + (1 if isinstance(nat_codes, list) and any(str(x or "").strip() for x in nat_codes) else 0)
                )
                out.append({
                    "name": f.stem,
                    "mtime": int(st.st_mtime),
                    "rules": rule_count,
                })
            except Exception:
                continue
        return out

    def save_quick_filter(self, raw_name: str, data: dict[str, Any], *, overwrite: bool = True) -> dict[str, Any]:
        with self._lock:
            safe = _safe_profile_name(raw_name)
            target = _quick_filter_path(safe)
            if target.exists() and not overwrite:
                return {"ok": False, "exists": True, "name": safe, "error": f"Quick filter '{safe}' already exists."}
            if not isinstance(data, dict):
                raise ValueError("Invalid quick filter payload")
            raw_fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
            clean_fields = {
                str(k): txt
                for k, v in raw_fields.items()
                if (txt := self._qf_bound_text(v))
            }
            raw_scope = str(data.get("scope") or "").strip().lower()
            clean_scope = raw_scope if raw_scope in ("all", "my_club", "club") else "all"
            clean_adv = self._sanitize_adv_filters(data.get("adv_filters"))
            bundle: dict[str, Any] = {
                "format": "fmpy27_quick_filter_v1",
                "name": safe,
                "saved_at": dt.datetime.now().isoformat(timespec="seconds"),
                "adv_filters": clean_adv,
                "fields": clean_fields,
                "scope": clean_scope,
                "pos": str(data.get("pos") or "").strip(),
            }
            src_tab = str(data.get("source_tab") or "").strip().lower()
            if src_tab in ("players", "stats"):
                bundle["source_tab"] = src_tab
            for sfield in ("stat_filters", "stat_pct_filters"):
                raw_s = data.get(sfield)
                if isinstance(raw_s, dict) and raw_s:
                    cleaned_s: dict[str, dict[str, str]] = {}
                    for sk, spec in raw_s.items():
                        if isinstance(spec, dict):
                            lo_s = self._qf_bound_text(spec.get("min"))
                            hi_s = self._qf_bound_text(spec.get("max"))
                            if lo_s or hi_s:
                                cleaned_s[str(sk)] = {"min": lo_s, "max": hi_s}
                    if cleaned_s:
                        bundle[sfield] = cleaned_s
            if isinstance(data.get("club_text"), str) and data["club_text"].strip():
                bundle["club_text"] = data["club_text"].strip()
            if isinstance(data.get("nation_codes"), list) and data["nation_codes"]:
                clean_nats = list(dict.fromkeys(str(x).strip().upper() for x in data["nation_codes"] if str(x or "").strip()))
                if clean_nats:
                    bundle["nation_codes"] = clean_nats
            if data.get("vs_same_pos") is not None:
                bundle["vs_same_pos"] = bool(data["vs_same_pos"])
            _write_json(target, bundle)
            return {"ok": True, "name": safe, "quick_filters": self.list_quick_filters()}

    def load_quick_filter(self, raw_name: str) -> dict[str, Any]:
        with self._lock:
            safe = _safe_profile_name(raw_name)
            target = _quick_filter_path(safe)
            if not target.is_file():
                raise FileNotFoundError(f"Quick filter '{safe}' not found")
            data = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Corrupt quick filter file")
            return {"ok": True, "name": safe, "filter": data, "quick_filters": self.list_quick_filters()}

    def rename_quick_filter(self, old_raw: str, new_raw: str, *, overwrite: bool = False) -> dict[str, Any]:
        with self._lock:
            old_safe = _safe_profile_name(old_raw)
            new_safe = _safe_profile_name(new_raw)
            src = _quick_filter_path(old_safe)
            dst = _quick_filter_path(new_safe)
            if not src.is_file():
                raise FileNotFoundError(f"Quick filter '{old_safe}' not found")
            if old_safe == new_safe:
                return {"ok": True, "name": new_safe, "quick_filters": self.list_quick_filters()}
            is_case_only = old_safe.lower() == new_safe.lower()
            if dst.exists() and not is_case_only and not overwrite:
                return {"ok": False, "exists": True, "name": new_safe, "error": f"Quick filter '{new_safe}' already exists."}
            data = json.loads(src.read_text(encoding="utf-8"))
            if is_case_only:
                tmp_path = src.parent / f".{old_safe}.{uuid.uuid4().hex[:8]}.rename_tmp"
                src.replace(tmp_path)
                dst_exact = QUICK_FILTERS_DIR / f"{new_safe}.json"
                if isinstance(data, dict):
                    data["name"] = new_safe
                    _write_json(dst_exact, data)
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                else:
                    tmp_path.replace(dst_exact)
            else:
                if isinstance(data, dict):
                    data["name"] = new_safe
                    _write_json(dst, data)
                else:
                    src.replace(dst)
                try:
                    if dst.exists() and src.exists() and not os.path.samefile(src, dst):
                        src.unlink()
                except OSError:
                    pass
            return {"ok": True, "name": new_safe, "quick_filters": self.list_quick_filters()}

    def delete_quick_filter(self, raw_name: str) -> dict[str, Any]:
        with self._lock:
            safe = _safe_profile_name(raw_name)
            target = _quick_filter_path(safe)
            if target.is_file():
                target.unlink()
            return {"ok": True, "deleted": safe, "quick_filters": self.list_quick_filters()}

    def status_payload(self, *, include_auto: bool = False) -> dict[str, Any]:
        with self._lock:
            files = self.list_available_files()
            return {
                "config": self.config,
                "save": {
                    "name": self.save_path.name,
                    "path": str(self.save_path),
                    "game": self.save_info.game if self.save_info else "FM27",
                    "build": self.save_info.build if self.save_info else "",
                    "game_date": str(self.save_info.game_date) if self.save_info else "",
                    "player_count": self._player_count,
                    "managed_club": self.managed_club_name,
                    "db_memory_mb": round(self._store.memory_bytes() / 1_048_576, 2) if self._store is not None else 0.0,
                    "is_exported_db": bool(self.save_path.suffix.lower() in (".db", ".sqlite", ".sqlite3")),
                }
                if self.save_path is not None
                else None,
                "active_export": self._active_export_payload(),
                "files": files,
                "roles": _ordered_role_entries(self.engine),
                "positions": list(self.engine.position_to_roles.keys()),
                "pos_roles": self.engine.position_to_roles,
                "gk_roles": sorted(self.engine.gk_roles),
                "skills": [
                    {"id": tid, "name": name}
                    for tid, name in sorted(_TRAIT_NAMES.items(), key=lambda item: item[1].lower())
                ],
                "nations": core_analyze.nation_catalog(),
                "currencies": core_analyze.currency_catalog(),
                "position_weights": self.engine.position_weights_metadata(),
                "attribute_curves": self.engine.attribute_curves_metadata(),
                "role_mods": self.engine.role_mods_metadata(),
                "weighings": self.weighings_payload(),
                "quick_filters": self.list_quick_filters(),
                "facepack_enabled": bool(str(self.config.get("facepack_dir") or "").strip()),
                "save_parser": self.save_parser_status(),
                "cpu_workers": self._parallel.workers if self._parallel is not None else (os.cpu_count() or 4),
                "default_profile": str(self.config.get("default_profile", "")),
                "profiles": self.list_profiles(),
                "shortlist_uids": self.shortlist_uids(),
                **({"active_view": self.active_view, "active_profile": self.active_profile,
                    "profile_notice": self.profile_notice} if include_auto else {}),
                "exp_ver": self.exports_version(),
            }

    # ── Shortlist Persistence & Helpers ───────────────────────────────
    def _load_shortlist_disk(self) -> dict[str, list[int]]:
        try:
            if self._shortlist_path.is_file():
                raw = json.loads(self._shortlist_path.read_text(encoding="utf-8"))
                by_save = raw.get("by_save") if isinstance(raw, dict) else None
                if isinstance(by_save, dict):
                    out: dict[str, list[int]] = {}
                    for k, vals in by_save.items():
                        if isinstance(vals, list):
                            seen: set[int] = set()
                            clean: list[int] = []
                            for v in vals:
                                if isinstance(v, bool):
                                    continue
                                try:
                                    iv = int(v)
                                except (TypeError, ValueError):
                                    continue
                                if iv not in seen:
                                    seen.add(iv)
                                    clean.append(iv)
                            if clean:
                                out[str(k)] = clean
                    return out
        except Exception:
            pass
        return {}

    def _save_shortlist_disk(self) -> None:
        try:
            _write_json(self._shortlist_path, {"by_save": self._shortlist_by_save})
        except Exception:
            pass

    def _shortlist_save_key(self) -> str:
        return self.save_path.name if self.save_path is not None else "_global"

    def shortlist_uids(self) -> list[int]:
        with self._meta_lock:
            return list(self._shortlist_by_save.get(self._shortlist_save_key(), []))

    def shortlist_set(self) -> set[int]:
        with self._meta_lock:
            return set(self._shortlist_by_save.get(self._shortlist_save_key(), []))

    def toggle_shortlist(self, uid: int) -> tuple[bool, int]:
        iv = int(uid)
        with self._meta_lock:
            key = self._shortlist_save_key()
            cur = list(self._shortlist_by_save.get(key, []))
            if iv in cur:
                cur = [x for x in cur if x != iv]
                added = False
            else:
                cur.append(iv)
                added = True
            if cur:
                self._shortlist_by_save[key] = cur
            else:
                self._shortlist_by_save.pop(key, None)
            self._save_shortlist_disk()
            return added, len(cur)

    def clear_shortlist(self) -> None:
        with self._meta_lock:
            key = self._shortlist_save_key()
            if key in self._shortlist_by_save:
                self._shortlist_by_save.pop(key, None)
                self._save_shortlist_disk()

    def add_shortlist_uids(self, uids: list[int] | set[int] | tuple[int, ...]) -> tuple[int, int]:
        """Add unique valid player UIDs to the active save's shortlist; return (added_count, total_count)."""
        with self._meta_lock:
            key = self._shortlist_save_key()
            cur = list(self._shortlist_by_save.get(key, []))
            seen = set(cur)
            added = 0
            for raw in uids:
                if isinstance(raw, bool):
                    continue
                try:
                    iv = int(raw)
                except (TypeError, ValueError):
                    continue
                if iv > 0 and iv not in seen:
                    seen.add(iv)
                    cur.append(iv)
                    added += 1
            if cur:
                self._shortlist_by_save[key] = cur
            if added > 0:
                self._save_shortlist_disk()
            return added, len(cur)

    def export_shortlist_json(self, dest_path: Path, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Write a portable FMPY27 shortlist JSON bundle (UIDs + safe player summary metadata)."""
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        sl_uids = self.shortlist_uids()
        by_uid = {int(r["uid"]): r for r in (rows or []) if isinstance(r, dict) and r.get("uid") is not None}
        players_out: list[dict[str, Any]] = []
        for uid in sl_uids:
            r = by_uid.get(uid)
            if r is not None:
                players_out.append({
                    "uid": uid,
                    "name": str(r.get("name") or ""),
                    "age": r.get("age"),
                    "club": str(r.get("club") or ""),
                    "nation_code": str(r.get("nation_code") or ""),
                    "positions": str(r.get("positions") or ""),
                })
            else:
                players_out.append({"uid": uid})
        bundle = {
            "format": "fmpy27_shortlist_v1",
            "save": self._shortlist_save_key(),
            "exported_at": dt.datetime.now().isoformat(timespec="seconds"),
            "count": len(sl_uids),
            "uids": sl_uids,
            "players": players_out,
        }
        _write_json(dest, bundle)
        return {"ok": True, "path": str(dest), "count": len(sl_uids)}

    @staticmethod
    def parse_shortlist_file(src_path: Path) -> list[int]:
        """Parse player UIDs from an exported FMPY27 shortlist (.json) or CSV/text file."""
        p = Path(src_path)
        suf = p.suffix.lower()
        out: list[int] = []
        seen: set[int] = set()

        def _push(v: Any) -> None:
            if isinstance(v, bool) or v is None:
                return
            s = str(v).strip()
            if s.lower().startswith("r-"):
                s = s[2:]
            try:
                iv = int(s)
            except ValueError:
                return
            if iv > 0 and iv not in seen:
                seen.add(iv)
                out.append(iv)

        if suf == ".json":
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for u in (raw.get("uids") or []):
                    _push(u)
                for pl in (raw.get("players") or []):
                    if isinstance(pl, dict):
                        _push(pl.get("uid"))
                by_save = raw.get("by_save")
                if isinstance(by_save, dict) and not out:
                    for vals in by_save.values():
                        if isinstance(vals, list):
                            for u in vals:
                                _push(u)
            elif isinstance(raw, list):
                for item in raw:
                    _push(item.get("uid") if isinstance(item, dict) else item)
            return out

        if suf in (".html", ".htm"):
            try:
                exp = load_export(p)
                for u in exp.uids:
                    _push(u)
                return out
            except Exception:
                pass

        import csv as _csv
        text = p.read_text(encoding="utf-8-sig", errors="replace")
        if suf == ".csv":
            lines = text.splitlines()
            first = lines[0] if lines else ""
            delim = ";" if (first.count(";") > first.count(",") and first.count(";") >= first.count("\t")) else ("\t" if first.count("\t") > first.count(",") else ",")
            reader = _csv.reader(lines, delimiter=delim)
            header = next(reader, None)
            if header is not None:
                uid_col = -1
                for idx, h in enumerate(header):
                    hl = str(h).strip().lower()
                    if hl in ("uid", "unique id", "id", "player_uid", "player id", "unique_id"):
                        uid_col = idx
                        break
                if uid_col >= 0:
                    for row in reader:
                        if uid_col < len(row):
                            _push(row[uid_col])
                    return out
                if header:
                    _push(header[0])
                for row in reader:
                    if row:
                        _push(row[0])
            return out

        for line in text.splitlines():
            tok = line.strip().split(",")[0].strip()
            _push(tok)
        return out

    # ── Native Rust Zero-Dict Parallel Statistics Engine ───────────────
    def _stats_hidden_keys(self) -> set[str]:
        priv = _normalize_privacy_config(self.config.get("privacy"))
        hidden = _privacy_hidden_keys(priv)
        if priv.get("attribute_masking_mode", "off") != "off":
            hidden.update(("pace", "acc", "sta", "jmp"))
            if priv.get("mask_hide_unscouted_ratings", False):
                hidden.update(("best_ip_score", "best_oop_score"))
        # FM27 archived season history omits pressure counts -> hide pressure rates/pct on archived & all-season views
        if self._stats_active_season != "current":
            hidden.update(("press_att_p90", "press_comp_p90", "press_pct"))
        return hidden

    def _stats_hidden_ids(self) -> set[int]:
        from stats_engine import STAT_ID_BY_KEY
        return {STAT_ID_BY_KEY[k] for k in self._stats_hidden_keys() if k in STAT_ID_BY_KEY}

    def _ensure_stats_derived_locked(self, store: CompactPlayerStore) -> None:
        """Fast O(1) check via Rust fm_cs_has_derived; auto-restores derived cols after idle trim or config change."""
        skey = self._loaded_source_key or str(self.save_path or "")
        store.prepare_and_fill_groups(
            {"development", "best_ip", "best_oop"},
            self.config,
            self.engine,
            parallel=self._parallel,
            source_key=skey,
        )

    def _clear_stats_season_cache_locked(self) -> None:
        with self._adv_stats_lock:
            self._adv_stats_cache = None
            self._adv_stats_key = ""
            self._stats_season_gen += 1
            self._stats_active_season = "current"
            self._stats_active_real_count = None
            self._stats_history_loaded = False
            self._stats_history_key = ""
            self._stats_history_supported = True
            self._stats_available_years = []
            self._stats_season_bundles_z.clear()

    @staticmethod
    def _stats_season_label(season_key: str) -> str:
        sk = str(season_key or "current").strip()
        if sk == "all":
            return "All Seasons (So Far)"
        if sk.startswith("year:"):
            yr = sk[5:].strip()
            return f"Season {yr}" if yr else "Past Season"
        return "Current Season"

    @staticmethod
    def _attach_stats_bundle_z_locked(
        store: CompactPlayerStore,
        bundle_z: tuple[bytes, bytes, int, int] | None,
    ) -> bool:
        if bundle_z is None or not bundle_z[0]:
            # Clear active match stats cleanly
            return store.attach_stats_raw(array("q"), array("H"), 10) >= 0
        z_uids, z_fields, rating_scale, _cnt = bundle_z
        u_arr = array("q")
        u_arr.frombytes(zlib.decompress(z_uids))
        f_arr = array("H")
        f_arr.frombytes(zlib.decompress(z_fields))
        rc = store.attach_stats_raw(u_arr, f_arr, max(1, int(rating_scale)))
        del u_arr, f_arr
        return rc >= 0

    def _extract_season_history_isolated(self, save_path: Path, exp_key: str) -> dict[str, Any]:
        """Decode archived seasons in a short-lived subprocess when possible so fmsave never bloats GUI RAM."""
        use_isolated_worker = (
            isinstance(fmsave, _LazyFmsaveProxy)
            and fmsave.open is _LazyFmsaveProxy.open
            and "fmsave" not in sys.modules
            and save_path.is_file()
        )
        if use_isolated_worker:
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            env = dict(os.environ)
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            py_cli = self._cli_python_executable()
            res = subprocess.run(
                [
                    str(py_cli),
                    str(LOGIC_DIR / "save_importer.py"),
                    "--season-history-pipe",
                    str(save_path),
                    str(exp_key),
                ],
                capture_output=True,
                env=env,
                creationflags=flags,
                timeout=120,
            )
            if res.returncode == 0 and res.stdout:
                return _save_importer.unpack_season_history_wire(res.stdout)
            err_lines = (res.stderr or b"").decode("utf-8", errors="replace").strip().splitlines()
            err_msg = err_lines[-1] if err_lines else f"Season history worker exited ({res.returncode})."
            raise ValueError(err_msg)
        return _save_importer.extract_season_history_bundles(save_path, exp_key, reader=fmsave)

    @staticmethod
    def _empty_stats_payload() -> dict[str, Any]:
        return {
            "ready": False,
            "has_match_stats": False,
            "active_count": 0,
            "total_with_mins": 0,
            "stats_mem_bytes": 0,
            "save_key": "",
            "managed_uid": None,
            "season": "current",
            "season_label": "Current Season",
            "history_supported": False,
            "history_loaded": False,
            "available_years": [],
            "history_notice": "",
        }

    def ensure_advanced_stats(self, season: str | None = None) -> dict[str, Any]:
        """Ensure derived scouting columns exist & attach the requested season stats matrix.

        - 'current' (default): fast Rust SPAN_REGION path, zero historical overhead.
        - 'all' / 'year:YYYY' / '__load_years__': lazily decodes player_season_history() once per
          save in an isolated subprocess (0 MB fmsave bloat in GUI RAM) into compact zlib bundles so
          subsequent season switches take ~5-35 ms.
        - Generation-guarded so superseded out-of-order workers NEVER overwrite self._store or
          self._stats_active_season behind a newer request's back.
        """
        req_raw = str(season).strip() if season is not None else ""
        notice = ""

        # Phase 1: Snapshot state under self._lock, bump generation, check if history decode is needed
        need_history_decode = False
        save_path_snap: Path | None = None
        skey_snap = ""
        loaded_key_snap = ""
        store_snap: CompactPlayerStore | None = None

        with self._lock:
            if self._store is None or self.save_path is None:
                return self._empty_stats_payload()
            self._stats_season_gen += 1
            my_gen = self._stats_season_gen
            skey = self._loaded_source_key or str(self.save_path)
            store = self._store
            store_snap = store
            loaded_key_snap = skey
            skey_snap = store.meta.get("source_key", skey)
            is_fm_save = self.save_path.suffix.lower() not in (".db", ".sqlite", ".sqlite3")

            if (
                (store.meta.get("stats_ready") == "0" or store.meta.get("full_stats_ready") == "0")
                and is_fm_save
            ):
                _save_importer.attach_full_season_stats_to_store(
                    store,
                    self.save_path,
                    skey_snap,
                    parser_mode=self.effective_save_parser_mode(),
                    reader=fmsave,
                )

            target_season = req_raw or self._stats_active_season or "current"
            if target_season != "current":
                if not is_fm_save:
                    target_season = "current"
                    notice = "Past seasons require loading the FM27 .fm save directly."
                elif not self._stats_history_loaded or self._stats_history_key != skey:
                    need_history_decode = True
                    save_path_snap = self.save_path

        # Phase 2: Serialized, lock-free one-time history decode (never holds self._lock, never duplicates decodes)
        hist_res: dict[str, Any] | None = None
        if need_history_decode and save_path_snap is not None:
            with self._stats_history_decode_lock:
                # Re-check under self._lock in case another thread already decoded or switched saves
                with self._lock:
                    cur_skey = (
                        self._store.meta.get("source_key", self._loaded_source_key or str(self.save_path))
                        if (self._store is not None and self.save_path is not None)
                        else ""
                    )
                    if self._store is not store_snap or cur_skey != skey_snap:
                        return self._empty_stats_payload()
                    already_done = bool(
                        self._stats_history_loaded and self._stats_history_key == loaded_key_snap
                    )
                if not already_done:
                    hist_res = self._extract_season_history_isolated(save_path_snap, skey_snap)

        # Phase 3 (atomic with Phase 2 write-back under ONE self._lock acquire — zero lock gap!):
        with self._lock:
            if self._store is None or self.save_path is None:
                return self._empty_stats_payload()
            skey = self._loaded_source_key or str(self.save_path)
            store = self._store
            cur_skey = store.meta.get("source_key", skey)
            if store is not store_snap or cur_skey != skey_snap:
                # Save changed while this worker ran — do NOT mutate the newly loaded save!
                return self._empty_stats_payload()

            if hist_res is not None and (not self._stats_history_loaded or self._stats_history_key != skey):
                self._stats_available_years = list(hist_res.get("years") or [])
                self._stats_season_bundles_z = (
                    dict(hist_res.get("bundles_z") or {}) if self._stats_available_years else {}
                )
                self._stats_history_supported = bool(hist_res.get("history_supported", True))
                self._stats_history_loaded = True
                self._stats_history_key = skey

            managed_uid = self.managed_club_uid
            is_fm_save = self.save_path.suffix.lower() not in (".db", ".sqlite", ".sqlite3")

            # Only switch active Rust matrix if this request has NOT been superseded by a newer one!
            if my_gen == self._stats_season_gen:
                target_season = req_raw or self._stats_active_season or "current"
                if not is_fm_save:
                    target_season = "current"
                elif target_season == "__load_years__":
                    if self._stats_available_years:
                        best_yr = max(
                            self._stats_available_years,
                            key=lambda y: (int(y.get("player_count") or 0) >= 500, int(y.get("year") or 0)),
                        )
                        target_season = str(best_yr.get("key") or "current")
                    else:
                        target_season = "current"
                        notice = "No completed past seasons with match minutes in this save yet."
                elif target_season != "current":
                    if not self._stats_available_years:
                        target_season = "current"
                        notice = "No completed past seasons with match minutes in this save yet."
                    elif target_season not in self._stats_season_bundles_z:
                        target_season = "current"

                if target_season != self._stats_active_season:
                    attached_ok = False
                    real_cnt_override: int | None = None
                    if target_season in self._stats_season_bundles_z:
                        bz = self._stats_season_bundles_z.get(target_season)
                        attached_ok = self._attach_stats_bundle_z_locked(store, bz)
                        real_cnt_override = int(bz[3]) if bz is not None else 0
                    elif target_season == "current" and is_fm_save:
                        attached_ok = bool(
                            _save_importer.attach_full_season_stats_to_store(
                                store,
                                self.save_path,
                                cur_skey,
                                parser_mode=self.effective_save_parser_mode(),
                                reader=fmsave,
                            )
                        )
                        real_cnt_override = None
                    if attached_ok:
                        self._stats_active_season = target_season
                        self._stats_active_real_count = real_cnt_override
                    else:
                        raise RuntimeError(f"Failed to attach {self._stats_season_label(target_season)} stats matrix.")

            self._ensure_stats_derived_locked(store)
            has_ms_raw, active_cnt_raw, mem_bytes = store.stats_meta()
            if self._stats_active_real_count is not None:
                active_cnt = int(self._stats_active_real_count)
                has_ms = bool(active_cnt > 0)
            else:
                active_cnt = int(active_cnt_raw)
                has_ms = bool(has_ms_raw)
            payload = {
                "ready": True,
                "has_match_stats": has_ms,
                "active_count": active_cnt,
                "total_with_mins": active_cnt,
                "stats_mem_bytes": int(mem_bytes),
                "save_key": skey,
                "managed_uid": managed_uid,
                "season": self._stats_active_season,
                "season_label": self._stats_season_label(self._stats_active_season),
                "history_supported": bool(is_fm_save and self._stats_history_supported),
                "history_loaded": bool(self._stats_history_loaded and self._stats_history_key == skey),
                "available_years": list(self._stats_available_years) if self._stats_history_key == skey else [],
                "history_notice": notice,
            }
            with self._adv_stats_lock:
                self._adv_stats_cache = payload
                self._adv_stats_key = skey
            return payload

    def release_stats_cache(self) -> None:
        """Drop ephemeral Rust StatsSoaCache immediately (0 bytes idle stats RAM)."""
        store = self._store
        if store is not None:
            try:
                store.release_stats_cache()
            except Exception:
                pass

    def stats_query_table(
        self,
        *,
        min_mins: int = 270,
        shortlist_uids: Iterable[int] | None = None,
        shortlist_only: bool = False,
        pos_mask_filter: int = 0,
        query: str = "",
        stat_ids: Sequence[int] = (),
        sort_col: int = -4,
        sort_desc: bool = True,
        sort_by_pct: bool = False,
        vs_same_pos: bool = True,
        allowed_uids: Iterable[int] | None = None,
    ) -> bytes:
        with self._lock:
            store = self._store
            if store is None:
                return b""
            self._ensure_stats_derived_locked(store)
            hidden_ids = self._stats_hidden_ids()
            safe_ids = [255 if int(s) in hidden_ids else int(s) for s in stat_ids]
            eff_sort_col = int(sort_col)
            if eff_sort_col not in (-4, -3, -2, -1) and not (0 <= eff_sort_col < len(safe_ids)):
                eff_sort_col = -4
            elif 0 <= eff_sort_col < len(safe_ids) and safe_ids[eff_sort_col] == 255:
                eff_sort_col = -4
            return store.stats_query_table(
                min_mins=min_mins,
                shortlist_uids=shortlist_uids,
                shortlist_only=shortlist_only,
                pos_mask_filter=pos_mask_filter,
                query=query,
                stat_ids=safe_ids,
                sort_col=eff_sort_col,
                sort_desc=sort_desc,
                sort_by_pct=sort_by_pct,
                vs_same_pos=vs_same_pos,
                allowed_uids=allowed_uids,
            )

    def stats_query_scatter(
        self,
        *,
        min_mins: int = 270,
        shortlist_uids: Iterable[int] | None = None,
        shortlist_only: bool = False,
        pos_mask_filter: int = 0,
        query: str = "",
        x_stat: int = 12,
        y_stat: int = 14,
        xmin: float | None = None,
        xmax: float | None = None,
        ymin: float | None = None,
        ymax: float | None = None,
        allowed_uids: Iterable[int] | None = None,
    ) -> bytes:
        with self._lock:
            store = self._store
            if store is None:
                return b""
            hidden_ids = self._stats_hidden_ids()
            if int(x_stat) in hidden_ids or int(y_stat) in hidden_ids:
                return b""
            self._ensure_stats_derived_locked(store)
            return store.stats_scatter(
                min_mins=min_mins,
                shortlist_uids=shortlist_uids,
                shortlist_only=shortlist_only,
                pos_mask_filter=pos_mask_filter,
                query=query,
                x_stat=x_stat,
                y_stat=y_stat,
                xmin=xmin,
                xmax=xmax,
                ymin=ymin,
                ymax=ymax,
                allowed_uids=allowed_uids,
            )

    # ── Native Parallel Rust Clubs Analytics Engine ───────────────────
    def _clubs_privacy_flags(self) -> int:
        priv = _normalize_privacy_config(self.config.get("privacy"))
        flags = 0
        if priv.get("hide_ca"):
            flags |= 1
        if priv.get("hide_pa"):
            flags |= 2
        if priv.get("hide_proj_ca"):
            flags |= 4
        if priv.get("attribute_masking_mode", "off") != "off" and priv.get("mask_hide_unscouted_ratings", False):
            flags |= 8
        if priv.get("hide_reputation"):
            flags |= 16
        return flags

    def ensure_clubs_data(self) -> dict[str, Any]:
        """Lazily attach club metadata & extras (lock-free isolated subprocess so fmsave + game_db never freeze or bloat GUI RAM!)."""
        # Phase 1: Snapshot state under self._lock
        with self._lock:
            store = self._store
            save_path = self.save_path
            if store is None or save_path is None:
                return {"ready": False, "save_key": "", "club_count": 0}
            skey = self._loaded_source_key or str(save_path)
            if store.meta.get("stats_ready") == "0":
                try:
                    self._ensure_store_season_stats()
                except Exception:
                    pass
            self._ensure_stats_derived_locked(store)
            need_meta = (not store.has_clubs_meta()) or (self._clubs_extras_key != skey)
            if not need_meta:
                return {
                    "ready": True,
                    "save_key": skey,
                    "has_meta": store.has_clubs_meta(),
                    "club_count": store.club_count,
                }
            is_db_save = save_path.suffix.lower() in (".db", ".sqlite", ".sqlite3")
            if is_db_save:
                if not store.has_clubs_meta():
                    try:
                        store.attach_clubs_meta(_save_importer.build_fallback_clubs_meta_blob(self.managed_club_uid))
                    except Exception:
                        pass
                self._clubs_save_extras = {}
                self._clubs_extras_key = skey
                return {
                    "ready": True,
                    "save_key": skey,
                    "has_meta": store.has_clubs_meta(),
                    "club_count": store.club_count,
                }
            meta_source_key = str(store.meta.get("source_key", skey))
            managed_uid_snap = self.managed_club_uid
            py_cli = self._cli_python_executable()

        # Phase 2: Extract club metadata & extras WITHOUT holding self._lock so GUI queries stay responsive
        use_isolated_worker = (
            isinstance(fmsave, _LazyFmsaveProxy)
            and fmsave.open is _LazyFmsaveProxy.open
            and "fmsave" not in sys.modules
            and save_path.is_file()
        )
        meta_blob: bytes = b""
        extras_map: dict[int, dict[str, Any]] = {}
        pipe_err = ""
        if use_isolated_worker:
            try:
                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                env = dict(os.environ)
                env.pop("PYTHONDONTWRITEBYTECODE", None)
                mc_arg = str(managed_uid_snap) if managed_uid_snap is not None else "-1"
                res = subprocess.run(
                    [
                        str(py_cli),
                        str(LOGIC_DIR / "save_importer.py"),
                        "--clubs-meta-v2-pipe",
                        str(save_path),
                        meta_source_key,
                        mc_arg,
                    ],
                    capture_output=True,
                    env=env,
                    creationflags=flags,
                    timeout=90,
                )
                if res.returncode == 0 and res.stdout:
                    meta_blob, extras_map = _save_importer.unpack_clubs_meta_v2_wire(res.stdout)
                    if not meta_blob:
                        pipe_err = "Corrupt or truncated Clubs metadata payload from worker."
                else:
                    err_lines = (res.stderr or b"").decode("utf-8", errors="replace").strip().splitlines()
                    pipe_err = err_lines[-1] if err_lines else f"Clubs metadata worker exited ({res.returncode})."
            except Exception as exc:
                pipe_err = str(exc)
        else:
            meta_blob, extras_map = _save_importer.build_clubs_meta_and_extras(
                save_path,
                meta_source_key,
                managed_club_uid=managed_uid_snap,
                reader=fmsave,
            )

        # Phase 3: Re-acquire self._lock, verify save/store identity, and attach symmetrically
        with self._lock:
            cur_store = self._store
            cur_skey = self._loaded_source_key or str(self.save_path or "")
            if cur_store is not store or cur_skey != skey:
                return {"ready": False, "save_key": "", "club_count": 0}
            if not meta_blob:
                raise RuntimeError(pipe_err or "Could not extract Clubs metadata from save. Reload the save and try again.")
            rc_att = cur_store.attach_clubs_meta(meta_blob)
            if rc_att < 0:
                raise RuntimeError(f"Failed to attach clubs metadata (rc={rc_att}).")
            self._clubs_save_extras = extras_map
            self._clubs_extras_key = skey
            return {
                "ready": True,
                "save_key": skey,
                "has_meta": cur_store.has_clubs_meta(),
                "club_count": cur_store.club_count,
            }

    def release_clubs_cache(self) -> None:
        with self._lock:
            store = self._store
            if store is not None:
                try:
                    store.release_clubs_cache()
                except Exception:
                    pass

    def clubs_extras(self, *, gender: int = 0) -> dict[int, dict[str, Any]]:
        """Return merged per-club extras (stadiums, facilities, finances, parent club + fast squad aggregates)."""
        with self._lock:
            store = self._store
            if store is None:
                return {}
            skey = self._loaded_source_key or str(self.save_path or "")
            if store.meta.get("stats_ready") == "0":
                try:
                    self._ensure_store_season_stats()
                except Exception:
                    pass
            self._ensure_stats_derived_locked(store)
            priv = _normalize_privacy_config(self.config.get("privacy"))
            ref_iso = str(store.meta.get("game_date") or "").strip()
            if ref_iso in ("", "None") and self.save_info is not None and getattr(self.save_info, "game_date", None) is not None:
                try:
                    ref_iso = self.save_info.game_date.isoformat()
                except Exception:
                    ref_iso = ""
            if ref_iso == "None":
                ref_iso = ""
            gap_aware = bool((self.config.get("development") or {}).get("gap_aware", False))
            sq_agg = store.club_squad_aggregates(gender=gender, ref_date_iso=ref_iso, gap_aware=gap_aware)
            save_ex = self._clubs_save_extras if self._clubs_extras_key == skey else {}
            hide_ca = bool(priv.get("hide_ca"))
            hide_pa = bool(priv.get("hide_pa"))
            hide_dev = bool(priv.get("hide_dev_pct"))
            hide_rep = bool(priv.get("hide_reputation"))
            all_cuids = set(sq_agg.keys()) | set(save_ex.keys())
            merged: dict[int, dict[str, Any]] = {}
            for cuid in all_cuids:
                d: dict[str, Any] = {}
                se_d = save_ex.get(cuid)
                if se_d:
                    d.update(se_d)
                sq_d = sq_agg.get(cuid)
                if sq_d:
                    d.update(sq_d)
                if hide_ca:
                    d.pop("max_ca", None)
                if hide_pa:
                    d.pop("max_pa", None)
                if hide_dev:
                    d.pop("avg_dev_pct", None)
                if hide_rep:
                    d.pop("avg_player_rep", None)
                if d:
                    merged[cuid] = d
            return merged

    def clubs_facets_rich(
        self,
        *,
        gender: int = 0,
        min_squad: int = 1,
    ) -> tuple[list[tuple[int, str, str, int]], list[dict[str, Any]]]:
        with self._lock:
            store = self._store
            if store is None:
                return [], []
            self._ensure_stats_derived_locked(store)
            return store.clubs_facets_rich(
                gender=gender,
                min_squad=min_squad,
                privacy_flags=self._clubs_privacy_flags(),
            )

    def query_clubs(
        self,
        *,
        query: str = "",
        nation_id: int = -1,
        league: str = "",
        gender: int = 0,
        min_squad: int = 1,
        loaded_only: bool = False,
        has_manager_only: bool = False,
        sort_col: int = 7,
        sort_desc: bool = True,
    ) -> bytes:
        with self._lock:
            store = self._store
            if store is None:
                return b""
            if store.meta.get("stats_ready") == "0":
                try:
                    self._ensure_store_season_stats()
                except Exception:
                    pass
            self._ensure_stats_derived_locked(store)
            priv = _normalize_privacy_config(self.config.get("privacy"))
            pflags = self._clubs_privacy_flags()
            buf = store.clubs_query(
                query=query,
                nation_id=nation_id,
                league=league,
                gender=gender,
                min_squad=min_squad,
                loaded_only=loaded_only,
                has_manager_only=has_manager_only,
                sort_col=sort_col,
                sort_desc=sort_desc,
                privacy_flags=pflags,
            )
            # When Fog-of-War hides unscouted DWRS ratings (bit 8) but allows own club, preserve managed club's avg_ip/avg_oop
            if (pflags & 8) and priv.get("mask_allow_own_club", True) and len(buf) >= 16:
                try:
                    _tot, n_m, _n_ld, _pad = struct.unpack_from("<IIII", buf, 0)
                    rec_sz = struct.Struct("<6q3i3I8f3hH4B2I").size
                    if 16 + n_m * rec_sz <= len(buf):
                        own_rows: list[tuple[int, int]] = []
                        for r in range(int(n_m)):
                            ro = 16 + r * rec_sz
                            if buf[ro + 115] & 1:
                                cuid = int(struct.unpack_from("<q", buf, ro)[0])
                                own_rows.append((ro, cuid))
                        if own_rows:
                            ubuf = store.clubs_query(
                                query=query,
                                nation_id=nation_id,
                                league=league,
                                gender=gender,
                                min_squad=min_squad,
                                loaded_only=loaded_only,
                                has_manager_only=has_manager_only,
                                sort_col=0,
                                sort_desc=False,
                                privacy_flags=pflags & ~8,
                            )
                            if len(ubuf) >= 16:
                                _ut, un_m, _ul, _up = struct.unpack_from("<IIII", ubuf, 0)
                                if 16 + un_m * rec_sz <= len(ubuf):
                                    want_cuids = {c for _ro, c in own_rows}
                                    own_ratings: dict[int, tuple[float, float]] = {}
                                    for ur in range(int(un_m)):
                                        uro = 16 + ur * rec_sz
                                        if ubuf[uro + 115] & 1:
                                            ucuid = int(struct.unpack_from("<q", ubuf, uro)[0])
                                            if ucuid in want_cuids:
                                                ip_v, oop_v = struct.unpack_from("<ff", ubuf, uro + 92)
                                                own_ratings[ucuid] = (ip_v, oop_v)
                                    if own_ratings:
                                        ba = bytearray(buf)
                                        for ro, cuid in own_rows:
                                            pair = own_ratings.get(cuid)
                                            if pair is not None:
                                                struct.pack_into("<ff", ba, ro + 92, pair[0], pair[1])
                                        return bytes(ba)
                except Exception:
                    pass
            return buf

    def clubs_facets(
        self,
        *,
        gender: int = 0,
        min_squad: int = 1,
    ) -> tuple[list[tuple[int, str, str, int]], list[tuple[str, int]]]:
        with self._lock:
            store = self._store
            if store is None:
                return [], []
            self._ensure_stats_derived_locked(store)
            return store.clubs_facets(gender=gender, min_squad=min_squad)

    def club_colors(self) -> tuple[dict[int, tuple[int, int]], dict[str, tuple[int, int]]]:
        with self._lock:
            store = self._store
            if store is None:
                return {}, {}
            return store.club_colors_map()

    def resolve_quick_filter_uids(self, params: dict[str, Any]) -> list[int]:
        """Resolve exact matching player UIDs for Quick Filters (with full privacy/masking parity, zero row dicts)."""
        q_params = dict(params or {})
        q_params["limit"] = 0
        q_params["offset"] = 0
        q_params["sort_by"] = "uid"
        q_params["sort_bys"] = ["uid"]
        q_params["sort_dir"] = "asc"
        q_params["columns"] = ["uid"]
        q_params["uids_only"] = True
        res = self.query(q_params, cancel_existing=False)
        uids = res.get("uids")
        if isinstance(uids, list):
            return uids
        return [int(r["uid"]) for r in (res.get("rows") or ()) if r.get("uid") is not None]

    def stats_player_brief(self, uid: int) -> dict[str, Any] | None:
        with self._lock:
            store = self._store
            if store is None:
                return None
            self._ensure_stats_derived_locked(store)
            return store.stats_player_brief(int(uid))

    def stats_player_modal(
        self,
        uid1: int,
        *,
        uid2: int = 0,
        cohort_mode: int = 0,
        shortlist_uids: Iterable[int] | None = None,
        bench_ids: Sequence[int] = (),
        radar_ids: Sequence[int] = (),
    ) -> dict[str, Any] | None:
        with self._lock:
            store = self._store
            if store is None:
                return None
            self._ensure_stats_derived_locked(store)
            hidden_keys = self._stats_hidden_keys()
            hidden_ids = self._stats_hidden_ids()
            safe_bench = [int(s) for s in bench_ids if int(s) not in hidden_ids]
            safe_radar = [255 if int(s) in hidden_ids else int(s) for s in radar_ids]
            res = store.stats_player_modal(
                int(uid1),
                uid2=int(uid2 or 0),
                cohort_mode=int(cohort_mode),
                shortlist_uids=shortlist_uids,
                bench_ids=safe_bench,
                radar_ids=safe_radar,
            )
            if res is not None and hidden_keys:
                for pkey in ("player", "compare"):
                    rec = res.get(pkey)
                    if isinstance(rec, dict):
                        for hk in hidden_keys:
                            if hk in rec:
                                rec[hk] = None
            return res

    def stats_search_compare(
        self,
        *,
        query: str = "",
        prefer_bucket: int = 2,
        shortlist_uids: Iterable[int] | None = None,
        exclude_uid: int = 0,
        limit: int = 80,
    ) -> list[dict[str, Any]]:
        with self._lock:
            store = self._store
            if store is None:
                return []
            self._ensure_stats_derived_locked(store)
            priv = _normalize_privacy_config(self.config.get("privacy"))
            hide_ability = bool(priv.get("hide_ca") or priv.get("hide_proj_ca"))
            return store.stats_search_compare(
                query=query,
                prefer_bucket=prefer_bucket,
                shortlist_uids=shortlist_uids,
                exclude_uid=exclude_uid,
                limit=limit,
                hide_ability=hide_ability,
            )

    def search_players_for_compare(self, query_txt: str, *, limit: int = 35) -> list[dict[str, Any]]:
        """Fast fallback player picker search across ALL 44k players (including 0-min players)."""
        q = str(query_txt or "").strip()
        res = self.query({
            "scope": "all",
            "search": q,
            "sort_by": "proj_ca",
            "sort_dir": "desc",
            "limit": max(5, min(80, int(limit))),
            "columns": ["name", "age", "club", "positions", "ca", "proj_ca", "nation"],
            "use_export": False,
        }, cancel_existing=False)
        rows = list(res.get("rows") or [])
        if self._stats_active_season != "current":
            # Prevent Current Season base avg_rating from leaking onto 0-minute archived-season fallback rows
            for r in rows:
                if isinstance(r, dict):
                    r["avg_rating"] = None
                    r["minutes"] = 0
        return rows

    def _ensure_active_save_db(self, *, include_stats: bool = False) -> None:
        if self.save_path is None or not self._loaded_source_key:
            return
        if self._store is None:
            self._invalidate_db_sig()
            self._slab = None
            self.load_save(self.save_path, include_stats=include_stats, _cancel_inflight=False)

    def _ensure_store_season_stats(self) -> None:
        store = self._store
        if store is None or store.meta.get("stats_ready") != "0":
            return
        raw_path = store.meta.get("save_path", "")
        if not raw_path:
            return
        p = Path(raw_path)
        if p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            store.meta["stats_ready"] = "1"
            store.meta["full_stats_ready"] = "1"
            return
        _save_importer.attach_full_season_stats_to_store(
            store,
            p,
            store.meta.get("source_key", ""),
            parser_mode=self.effective_save_parser_mode(),
            reader=fmsave,
        )

    def query(
        self,
        params: dict[str, Any],
        *,
        full_roles: bool = False,
        cancel_existing: bool = True,
    ) -> dict[str, Any]:
        cancel_token = self._begin_query_token() if (not full_roles and cancel_existing) else CancelToken()
        with self._lock:
            if cancel_token.cancelled:
                return {"cancelled": True, "total_matched": 0, "returned": 0, "offset": 0, "elapsed_ms": 0.0, "rows": []}
            if self.save_path is None or (params.get("club_uid") is None and params.get("scope", "my_club") == "my_club" and self.managed_club_uid is None):
                return {"total_matched": 0, "returned": 0, "offset": 0, "elapsed_ms": 0.0, "rows": []}
            self._ensure_active_save_db(include_stats=False)
            store = self._store
            if store is None:
                return {"total_matched": 0, "returned": 0, "offset": 0, "elapsed_ms": 0.0, "rows": []}
            t0 = time.perf_counter()
            try:
                result = self._query_players_compact(store, params, full_roles, cancel_token=cancel_token)
            except InterruptedError:
                return {"cancelled": True, "total_matched": 0, "returned": 0, "offset": 0, "elapsed_ms": 0.0, "rows": []}
            result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            return result

    def _query_players_compact(
        self,
        store: CompactPlayerStore,
        params: dict[str, Any],
        full_roles: bool,
        *,
        cancel_token: CancelToken | None = None,
    ) -> dict[str, Any]:
        scope = str(params.get("scope", "my_club"))
        club_q = str(params.get("club", "")).strip().lower()
        search_q = str(params.get("search", "")).strip().lower()
        pos_q = str(params.get("pos", "")).strip()
        target_role = str(params.get("role", "")).strip() or None
        if target_role and target_role not in self.engine.role_weights:
            target_role = None

        raw_filters = params.get("col_filters") if isinstance(params.get("col_filters"), dict) else {}
        adv_filters = params.get("adv_filters") if isinstance(params.get("adv_filters"), dict) else {}
        ref_date = getattr(self.save_info, "game_date", None) if self.save_info is not None else None
        num_filters: dict[str, tuple[float | None, float | None]] = {}
        text_filters: dict[str, str] = {}
        nation_codes_filter: set[str] = set()
        for col_key, spec in raw_filters.items():
            if not isinstance(spec, dict):
                continue
            if col_key == "nation" and isinstance(spec.get("codes"), list):
                nation_codes_filter = {str(x).strip().upper() for x in spec["codes"] if str(x).strip()}
            bmin = _parse_bound(spec.get("min"))
            bmax = _parse_bound(spec.get("max"))
            if bmin is not None and bmax is not None and bmin > bmax:
                bmin, bmax = bmax, bmin
            if bmin is not None or bmax is not None:
                num_filters[col_key] = (bmin, bmax)
            txt = str(spec.get("text") or "").strip().lower()
            if txt:
                text_filters[col_key] = txt

        legacy_num = (
            ("age", params.get("min_age"), params.get("max_age")),
            ("ca", params.get("min_ca"), None),
            ("pa", params.get("min_pa"), None),
            ("gap", params.get("min_gap"), None),
            ("dev_pct", params.get("min_dev"), None),
        )
        for lkey, lmin, lmax in legacy_num:
            if lkey not in num_filters:
                bmin = _parse_bound(lmin)
                bmax = _parse_bound(lmax)
                if bmin is not None and bmin > 0 or bmax is not None:
                    num_filters[lkey] = (bmin if (bmin is not None and bmin > 0) else None, bmax)

        limit = int(params.get("limit") if params.get("limit") is not None else 200)
        offset = max(0, int(params.get("offset") or 0)) if limit > 0 else 0
        sort_by = str(params.get("sort_by") or ("role" if target_role else "proj_ca"))
        raw_sort_bys = params.get("sort_bys")
        sort_bys: list[str] = []
        if isinstance(raw_sort_bys, list):
            for sk in raw_sort_bys:
                s = str(sk).strip()
                if s and s not in sort_bys:
                    sort_bys.append(s)
        if not sort_bys:
            sort_bys = [sort_by]
        sort_desc = str(params.get("sort_dir", "desc")).lower() != "asc"
        privacy = _normalize_privacy_config(self.config.get("privacy"))
        hidden_keys = _privacy_hidden_keys(privacy)
        hidden_attr_names = {
            _HIDDEN_ATTR_KEY_TO_NAME[k]
            for k in privacy.get("hide_hidden_attrs", ())
            if k in _HIDDEN_ATTR_KEY_TO_NAME
        }
        raw_ecu = params.get("club_uid")
        exact_club_uid: int | None = None
        if raw_ecu is not None and not isinstance(raw_ecu, bool):
            try:
                exact_club_uid = int(raw_ecu)
            except (TypeError, ValueError):
                exact_club_uid = None
        masking_active = privacy["attribute_masking_mode"] != "off"
        is_own_club_only = (
            (self.managed_club_uid is not None and exact_club_uid == self.managed_club_uid)
            if exact_club_uid is not None
            else (scope == "my_club")
        )
        mask_blocks_external = masking_active and (not is_own_club_only or not privacy.get("mask_allow_own_club", True))
        _masked_attr_cols = {
            "pace", "acc", "sta", "jmp", "det", "work_rate", "nat_fit", "cons", "imp_m", "pres",
            "left_foot", "right_foot",
        }
        _masked_rating_cols = {"best_ip", "best_ip_score", "best_oop", "best_oop_score", "pure_ip", "pure_ip_score", "pure_oop", "pure_oop_score", "role", "target_score"}

        def _is_blocked_col(ck: str) -> bool:
            if ck in hidden_keys:
                return True
            if ck.startswith("attr:") and ck[5:] in hidden_attr_names:
                return True
            if mask_blocks_external:
                if ck.startswith("attr:") or ck in _masked_attr_cols:
                    return True
                if privacy.get("mask_hide_unscouted_ratings") and (ck.startswith("role:") or ck in _masked_rating_cols):
                    return True
            return False

        for bk in list(num_filters.keys()):
            if _is_blocked_col(bk):
                num_filters.pop(bk, None)
        for bk in list(text_filters.keys()):
            if _is_blocked_col(bk):
                text_filters.pop(bk, None)
        if mask_blocks_external and "foot_mode" in adv_filters:
            adv_filters = {k: v for k, v in adv_filters.items() if k != "foot_mode"}
        sort_bys = [sk for sk in sort_bys if not _is_blocked_col(sk)]
        if not sort_bys:
            sort_bys = ["name"]
            sort_desc = False
        sort_by = sort_bys[0]

        use_export_rows = bool(params.get("use_export", True)) and (scope != "my_club") and (self.active_export is not None)
        use_export = use_export_rows and (scope != "shortlist")
        export_uids = set(self.active_export.uids) if (use_export and self.active_export is not None) else None
        export_rows = self.active_export.rows_by_uid if (use_export_rows and self.active_export is not None) else None
        if scope == "shortlist" or bool(params.get("shortlist_only")):
            sl_uids = self.shortlist_set()
            if not sl_uids:
                return {
                    "total_matched": 0,
                    "returned": 0,
                    "offset": offset,
                    "rows": [],
                    "save_path": str(self.save_path) if self.save_path is not None else "",
                }
            export_uids = (export_uids & sl_uids) if export_uids is not None else sl_uids
            if scope == "shortlist":
                scope = "all"
        managed_uid = self.managed_club_uid
        managed_nat_id = self.managed_club_nation_id
        engine = self.engine
        filter_groups: set[str] = set()
        raw_columns = params.get("columns")
        columns = {c for c in raw_columns if isinstance(c, str)} if isinstance(raw_columns, list) else None
        display_groups = set(_GROUP_COLUMNS) if columns is None else {
            _COLUMN_GROUP[c] for c in columns if c in _COLUMN_GROUP
        }

        if "positions" in text_filters:
            filter_groups.add("position")
        for nkey in num_filters:
            col = _DB_NUM_COL.get(nkey)
            grp = _COLUMN_GROUP.get(col) if col else None
            if grp:
                filter_groups.add(grp)
            elif nkey.startswith("role:") or (nkey == "target_score" and target_role):
                filter_groups.add("position")

        default_min_pos = max(1, min(20, int(self.config["dwrs"].get("min_position_rating", 15))))

        def _parse_pos_specs(tokens: list[str]) -> list[tuple[int, int]]:
            parsed = core_analyze.parse_position_specs(tokens, default_min=default_min_pos)
            return [(POS_INDEX[lbl], mv) for lbl, mv in parsed.items() if lbl in POS_INDEX]

        position_spec_groups: list[list[tuple[int, int]]] = []
        if pos_q:
            position_spec_groups.append(_parse_pos_specs([t for t in pos_q.split(",") if t.strip()]))
        position_spec = raw_filters.get("positions")
        selected = position_spec.get("codes") if isinstance(position_spec, dict) else None
        if isinstance(selected, list) and selected:
            position_spec_groups.append(_parse_pos_specs([str(x) for x in selected]))

        use_strict_role_cols = bool(params.get("role_col_strict", True))
        role_engine, role_cache_key = self._role_column_engine(use_strict_role_cols)
        active_role_cache: dict[str, array] = {}
        role_to_plan = role_engine.role_to_plan_idx
        plan_specs = role_engine.plan_specs

        def _ensure_cached_roles(rids: Iterable[str]) -> None:
            needed = [r for r in dict.fromkeys(rids) if r in role_to_plan]
            if not needed or self._player_count < _PARALLEL_ROLE_THRESHOLD:
                return
            missing_plans: dict[int, tuple[Any, ...]] = {}
            for r in needed:
                pidx = role_to_plan[r]
                ck = (role_cache_key, pidx)
                arr = self._role_score_cache.get(ck)
                if arr is not None:
                    self._role_score_cache.move_to_end(ck)
                    active_role_cache[r] = arr
                elif pidx not in missing_plans:
                    missing_plans[pidx] = plan_specs[pidx]
            if not missing_plans:
                return
            # Build transient slab strictly for the duration of parallel role evaluation (zero persistent slab RAM!)
            slab = store.build_transient_slab(self._loaded_source_key or "")
            if slab.count == 0:
                return
            computed_map: dict[int, array] = {}
            if self._parallel is not None and ParallelEvaluator.spawn_supported():
                computed_map = self._parallel.compute_slab_plan_scores(
                    slab, missing_plans, cancel=cancel_token
                )
            else:
                from fast_kernels import POS_STRIDE, compile_plan_offset_eval
                attr_b = slab.attr_buf
                pos_b = slab.pos_buf
                dense_b = slab.dense_attr
                n = slab.count
                for pidx, spec in missing_plans.items():
                    fn = compile_plan_offset_eval(spec)
                    arr = array("d", [-1.0]) * (slab.max_row_id + 1)
                    rids_arr = slab.row_ids
                    off = 0
                    poff = 0
                    for i in range(n):
                        arr[rids_arr[i]] = fn(attr_b, off, dense_b[i], pos_b, poff)
                        off += ATTR_VEC_LEN
                        poff += POS_STRIDE
                    computed_map[pidx] = arr
            del slab
            for pidx, arr in computed_map.items():
                ck = (role_cache_key, pidx)
                self._role_score_cache[ck] = arr
                self._role_score_cache.move_to_end(ck)
                while len(self._role_score_cache) > _ROLE_CACHE_MAX:
                    self._role_score_cache.popitem(last=False)
            for r in needed:
                pidx = role_to_plan[r]
                arr = computed_map.get(pidx)
                if arr is None:
                    arr = self._role_score_cache.get((role_cache_key, pidx))
                if arr is not None:
                    active_role_cache[r] = arr

        def score(row_id: int, vec: bytes, pos_tup: bytes, role: str) -> float | None:
            arr = active_role_cache.get(role)
            if arr is not None and 0 <= row_id < len(arr):
                v = arr[row_id]
                return round(v, 2) if v >= 0.0 else None
            value = role_engine.evaluate_vec(vec, role, pos_tup)
            return round(value, 2) if value is not None else None

        req_roles: list[str] = []
        raw_roles = params.get("roles")
        if isinstance(raw_roles, list):
            for rr in raw_roles:
                rs = str(rr).strip()
                if rs in engine.role_weights and rs not in req_roles:
                    req_roles.append(rs)
        if target_role and target_role not in req_roles:
            req_roles.append(target_role)
        directions = params.get("sort_dirs")
        if not isinstance(directions, dict):
            directions = {}
        terms = {key: _resolve_sort_term(key, target_role, engine) for key in sort_bys}
        # Re-check resolved DB columns (e.g., unknown sort key defaulting to proj_ca when hidden)
        terms = {k: t for k, t in terms.items() if not (t[2] and _is_blocked_col(t[2]))}
        if not terms:
            terms = {"name": _resolve_sort_term("name", target_role, engine)}
            sort_desc = False
        if len(terms) > 1:
            first_k = next(iter(terms))
            terms = {k: t for k, t in terms.items() if t[4]} or {first_k: terms[first_k]}
        default_dir = "desc" if sort_desc else "asc"
        dirs = {k: "ASC" if directions.get(k, default_dir) == "asc" else "DESC" for k in terms}
        sort_db_cols = {col for _, _, col, _, _ in terms.values() if col}
        sort_role_ids = [rid for _, _, _, rid, _ in terms.values() if rid]

        for rkey in num_filters.keys():
            if isinstance(rkey, str) and rkey.startswith("role:"):
                rid = rkey[5:]
                if rid in engine.role_weights and rid not in req_roles:
                    req_roles.append(rid)
        for rid in sort_role_ids:
            if rid in engine.role_weights and rid not in req_roles:
                req_roles.append(rid)

        if not full_roles:
            role_filter_ids = [
                (target_role if rk == "target_score" else rk[5:])
                for rk in num_filters.keys()
                if isinstance(rk, str) and (rk.startswith("role:") or (rk == "target_score" and target_role))
            ]
            extra_export_roles = req_roles if limit <= 0 else ()
            _ensure_cached_roles([*sort_role_ids, *role_filter_ids, *extra_export_roles])

        if columns is None or _STAT_COLUMNS.intersection(columns) or _STAT_COLUMNS.intersection(sort_db_cols) or _STAT_COLUMNS.intersection(num_filters):
            self._ensure_store_season_stats()

        sort_groups = {_COLUMN_GROUP[c] for c in sort_db_cols if c in _COLUMN_GROUP}
        store.prepare_and_fill_groups(
            filter_groups | sort_groups | display_groups,
            self.config,
            engine,
            parallel=self._parallel,
            source_key=self._loaded_source_key or "",
            cancel=cancel_token,
        )

        page_indices, total = store.filter_and_sort(
            scope=scope,
            club_q=club_q,
            search_q=search_q,
            managed_uid=managed_uid,
            managed_nat_id=managed_nat_id,
            export_uids=export_uids,
            nation_codes_filter=nation_codes_filter,
            text_filters=text_filters,
            position_spec_groups=position_spec_groups,
            num_filters=num_filters,
            adv_filters=adv_filters,
            ref_date=ref_date,
            target_role=target_role,
            role_engine=role_engine,
            active_role_cache=active_role_cache,
            sort_terms=terms,
            sort_dirs=dirs,
            limit=limit,
            offset=offset,
            full_roles=full_roles,
            exact_club_uid=exact_club_uid,
            cancel=cancel_token,
        )

        if bool(params.get("uids_only")):
            return {
                "total_matched": total,
                "returned": len(page_indices),
                "offset": offset,
                "uids": store.uids_for_indices(page_indices),
                "rows": [],
                "save_path": str(self.save_path) if self.save_path is not None else "",
            }

        _pers_cols_need_dag = {
            "prof", "amb", "pres", "det", "work_rate", "nat_fit", "inj", "cons", "imp_m",
            "loyalty", "adaptability", "sportsmanship", "temperament", "controversy", "versatility", "dirtiness",
        }
        need_full_dag = (
            full_roles
            or bool(req_roles)
            or columns is None
            or any(c.startswith("attr:") or c in _pers_cols_need_dag for c in columns)
        )
        need_skills = columns is None or "skill_count" in columns or "skills" in columns
        hydrated_rows = store.hydrate_rows(
            page_indices,
            need_full_dag=need_full_dag,
            need_skills=need_skills,
        )
        rows = []
        attr_names = None if columns is None else tuple(c[5:] for c in columns if c.startswith("attr:") and c[5:] in ATTR_INDEX)
        club_names_cache: dict[int, str] | None = None
        for r in hydrated_rows:
            evaluated = None
            if full_roles:
                evaluated = engine.evaluate_player_vec(
                    r["attr_vec"],
                    r["pos_tuple"],
                    int(self.config["dwrs"].get("min_position_rating", 15)),
                    include_all_roles=True,
                )
            if evaluated is not None:
                if role_engine is engine:
                    scores = evaluated["all_scores"]
                else:
                    scores = role_engine.evaluate_player_vec(
                        r["attr_vec"],
                        r["pos_tuple"],
                        int(self.config["dwrs"].get("min_position_rating", 15)),
                        include_all_roles=True,
                    )["all_scores"]
            else:
                scores = {}
                for role in req_roles:
                    value = score(r["row_id"], r["attr_vec"], r["pos_tuple"], role)
                    if value is not None:
                        scores[role] = value
            extra = export_rows.get(r["uid"]) if export_rows is not None else None
            lp_club = ""
            lp_uid = r["loan_parent_club_uid"]
            if r["on_loan"] and lp_uid is not None and not isinstance(lp_uid, bool):
                lp_uid_i = int(lp_uid)
                if lp_uid_i >= 0 and lp_uid_i != r["club_uid"]:
                    if club_names_cache is None:
                        club_names_cache = store.club_names_by_uid()
                    lp_cand = str(club_names_cache.get(lp_uid_i, "")).strip()
                    if lp_cand and lp_cand.lower() not in ("free agent", str(r["club"] or "").strip().lower()):
                        lp_club = lp_cand
            row = _result_row(
                r,
                scores,
                req_roles,
                target_role,
                extra,
                full_roles,
                attr_names,
                include_skills=need_skills,
                loan_parent_club=lp_club,
            )
            if columns is not None:
                for group in _GROUP_COLUMNS.keys() - display_groups:
                    for col in _GROUP_COLUMNS[group]:
                        row.pop(col, None)
                for col in _STAT_COLUMNS - columns:
                    row.pop(col, None)
                if not need_full_dag:
                    for pcol in _pers_cols_need_dag - columns:
                        row.pop(pcol, None)
            _apply_privacy_to_row(
                row,
                club_uid=r["club_uid"],
                loan_parent_uid=r["loan_parent_club_uid"],
                managed_uid=managed_uid,
                privacy=privacy,
                export_row=extra,
            )
            rows.append(row)

        return {
            "total_matched": total,
            "returned": len(rows),
            "offset": offset,
            "rows": rows,
            "save_path": str(self.save_path) if self.save_path is not None else "",
        }

    def _strict_engine(self) -> DwrsEngine:
        dwrs_cfg = self.config["dwrs"]
        inc_hg = bool(dwrs_cfg.get("include_hidden_hg", True))
        rmode = str(dwrs_cfg.get("rating_mode", "strict"))
        if rmode == "positional_blank":
            return self.engine
        if rmode == "strict" and not dwrs_cfg.get("custom_role_weights") and not dwrs_cfg.get("custom_role_familiarity"):
            return self.engine
        eng = self._strict_engines.get(inc_hg)
        if eng is None:
            eng = DwrsEngine(
                LOGIC_DIR / "data" / "definitions_fm27.json",
                LOGIC_DIR / "data" / "harvestgreen-comparison.json",
                rating_mode="strict",
                include_hidden_hg=inc_hg,
                custom_weights=dwrs_cfg.get("custom_weights") or {},
                custom_curves=dwrs_cfg.get("custom_curves") or {},
                custom_role_mods={},
                pos_familiarity_boost=float(dwrs_cfg.get("pos_familiarity_boost", 0.0)),
                pos_familiarity_scope=str(dwrs_cfg.get("pos_familiarity_scope", "both")),
                custom_role_familiarity={},
                custom_synergies=dwrs_cfg.get("custom_synergies") or [],
            )
            self._strict_engines[inc_hg] = eng
        return eng

    def _strict_scores_for_vec(
        self,
        vec: tuple[int, ...],
        pos_tup: tuple[int, ...] | bytes | None = None,
    ) -> dict[str, float]:
        if str(self.config["dwrs"].get("rating_mode", "strict")) == "role_blank":
            return {}
        eng = self._strict_engine()
        out: dict[str, float] = {}
        for role_id, pos_label in _STRICT_CANONICAL_ROLES:
            sc = eng.evaluate_vec(vec, role_id, pos_tup)
            if sc is not None:
                out[pos_label] = round(sc, 2)
        return out

    def player_attributes_detail(self, uid: int, *, use_export: bool = True) -> dict[str, Any] | None:
        """Fast (~0.2 ms) privacy-masked attributes & hidden personality fetch for PlayerStatsModal (skips 79-role eval)."""
        with self._lock:
            store = self._store
            if store is None or self.save_path is None:
                return None
            r = store.get_row_by_uid(int(uid))
            if r is None:
                return None
            vec = tuple(r["attr_vec"])
            pos_tup = tuple(r["pos_tuple"])
            min_pos_rating = int(self.config["dwrs"].get("min_position_rating", 15))
            positions, gk, outfield = self.engine.position_info(pos_tup, min_pos_rating)
            is_gk = gk and not outfield
            privacy = _normalize_privacy_config(self.config.get("privacy"))
            extra_map = (self.active_export.rows_by_uid.get(int(uid), {}) if (use_export and self.active_export) else {})
            detail = {
                **{
                    key: r[key]
                    for key in (
                        "uid", "name", "age", "club", "left_foot", "right_foot",
                        "prof", "amb", "inj", "pres", "cons", "imp_m",
                        "loyalty", "adaptability", "sportsmanship", "temperament",
                        "controversy", "versatility", "dirtiness",
                    )
                },
                "attrs": dict(zip(ATTR_NAMES_ORDERED, vec)),
                "is_gk": is_gk,
                "positions": ", ".join(positions),
                "extra": extra_map,
            }
            return _apply_privacy_to_row(
                detail,
                club_uid=r["club_uid"],
                loan_parent_uid=r["loan_parent_club_uid"],
                managed_uid=self.managed_club_uid,
                privacy=privacy,
                export_row=(extra_map if use_export and extra_map else None),
            )

    def needs_cold_drawer_role_engine(self) -> bool:
        with self._lock:
            return (
                str(self.config["dwrs"].get("rating_mode", "strict")) == "strict"
                and self._empirical_role_engine is None
            )

    def player_drawer_roles(self, uid: int, *, raw_mode: bool = True) -> dict[str, float]:
        """Compute full IP/OOP role scores for PlayerDrawer (respecting Fog-of-War & privacy)."""
        with self._lock:
            if self.save_path is None:
                return {}
            store = self._store
            if store is None:
                return {}
            uid_i = int(uid)
            skey = self._loaded_source_key or ""
            privacy = _normalize_privacy_config(self.config.get("privacy"))
            cached = self._last_drawer_vec
            if cached is not None and cached[0] == skey and cached[1] == uid_i:
                _sk, _cu, vec, pos_tup, is_gk, c_uid, lp_uid = cached
            else:
                r = store.get_row_by_uid(uid_i)
                if r is None:
                    return {}
                vec = tuple(r["attr_vec"])
                pos_tup = tuple(r["pos_tuple"])
                min_pos_rating = int(self.config["dwrs"].get("min_position_rating", 15))
                _positions, gk, outfield = self.engine.position_info(pos_tup, min_pos_rating)
                is_gk = gk and not outfield
                c_uid = r["club_uid"]
                lp_uid = r["loan_parent_club_uid"]
            if _is_player_masked(c_uid, lp_uid, self.managed_club_uid, privacy) and privacy.get("mask_hide_unscouted_ratings"):
                return {}
            role_eng, _ = self._role_column_engine(use_strict_roles=False)
            roles = role_eng.valid_roles if raw_mode else (role_eng.gk_roles if is_gk else role_eng.outfield_roles)
            scores: dict[str, float] = {}
            for role in roles:
                score = role_eng.evaluate_vec(vec, role, pos_tup)
                if score is not None:
                    scores[role] = round(score, 2)
            return scores

    def player_detail(
        self,
        uid: int,
        *,
        drawer: str = "",
        use_export: bool = True,
        face_on_ready: Callable[[], None] | None = None,
        include_roles: bool = True,
    ) -> dict[str, Any] | None:
        with self._lock:
            if self.save_path is None:
                return None
            self._ensure_active_save_db(include_stats=not drawer)
            store = self._store
            if store is None:
                return None
            if not drawer:
                self._ensure_store_season_stats()
            r = store.get_row_by_uid(uid)
            if r is None:
                return None
            vec = tuple(r["attr_vec"])
            pos_tup = tuple(r["pos_tuple"])
            pos_ratings = {lbl: int(pos_tup[i]) for i, (lbl, _) in enumerate(POSITION_TO_FMSAVE) if i < len(pos_tup)}
            strict_scores = self._strict_scores_for_vec(vec, pos_tup)
            min_pos_rating = int(self.config["dwrs"].get("min_position_rating", 15))
            privacy = _normalize_privacy_config(self.config.get("privacy"))
            extra_map = (self.active_export.rows_by_uid.get(uid, {}) if (use_export and self.active_export) else {})
            lp_club = ""
            lp_uid = r["loan_parent_club_uid"]
            if r["on_loan"] and lp_uid is not None and not isinstance(lp_uid, bool):
                lp_uid_i = int(lp_uid)
                if lp_uid_i >= 0 and lp_uid_i != r["club_uid"]:
                    lp_cand = str(store.club_names_by_uid().get(lp_uid_i, "")).strip()
                    if lp_cand and lp_cand.lower() not in ("free agent", str(r["club"] or "").strip().lower()):
                        lp_club = lp_cand
            if drawer:
                positions, gk, outfield = self.engine.position_info(pos_tup, min_pos_rating)
                is_gk = gk and not outfield
                scores: dict[str, float] = {}
                roles_deferred = False
                if include_roles:
                    role_eng, _ = self._role_column_engine(use_strict_roles=False)
                    roles = role_eng.valid_roles if drawer == "raw" else (role_eng.gk_roles if is_gk else role_eng.outfield_roles)
                    for role in roles:
                        score = role_eng.evaluate_vec(vec, role, pos_tup)
                        if score is not None:
                            scores[role] = round(score, 2)
                else:
                    roles_deferred = True
                face_path, face_pending = self.resolve_face_nonblocking(uid, on_ready=face_on_ready)
                detail = {
                    **{key: r[key] for key in ("uid", "name", "age", "club", "ca", "pa", "value_num", "release_clause_num", "release_clause_info", "wage_wk_num", "wage_yr_num", "contract_end_str", "height_num", "left_foot", "right_foot", "prof", "amb", "inj", "pres", "cons", "imp_m", "loyalty", "adaptability", "sportsmanship", "temperament", "controversy", "versatility", "dirtiness", "rep_current", "rep_home", "rep_world", "rep_bucket", "club_reputation")},
                    "on_loan": bool(r["on_loan"]),
                    "loan_parent_club_uid": r["loan_parent_club_uid"],
                    "loan_parent_club": lp_club,
                    "has_face": face_path is not None,
                    "face_path": str(face_path) if face_path is not None else "",
                    "face_pending": bool(face_pending),
                    "roles_deferred": roles_deferred,
                    "skill_count": len(r["skill_ids"]) if r["skill_ids"] is not None else None,
                    "skills": _skill_names(r["skill_ids"]),
                    "nation_keys": [k for k in (r["nation_keys"] or "").split(",") if k],
                    "attrs": dict(zip(ATTR_NAMES_ORDERED, vec)), "all_scores": scores,
                    "strict_scores": strict_scores,
                    "pos_ratings": pos_ratings,
                    "is_gk": is_gk, "positions": ", ".join(positions),
                    "extra": extra_map,
                }
                if isinstance(detail.get("pa"), (int, float)) and detail["pa"] < 0:
                    detail["pa"] = None
                out_detail = _apply_privacy_to_row(
                    detail,
                    club_uid=r["club_uid"],
                    loan_parent_uid=r["loan_parent_club_uid"],
                    managed_uid=self.managed_club_uid,
                    privacy=privacy,
                    export_row=(extra_map if use_export and extra_map else None),
                )
                self._last_drawer_vec = (
                    self._loaded_source_key or "",
                    int(uid),
                    vec,
                    pos_tup,
                    bool(is_gk),
                    r["club_uid"],
                    r["loan_parent_club_uid"],
                )
                return out_detail
            dev_inputs = struct.unpack("<14h", r["dev_inputs"])
            dev = compute_development_from_inputs(dev_inputs, self.config["development"], is_gk=is_gk_pos_tuple(pos_tup))
            eval_res = self.engine.evaluate_player_vec(
                vec,
                pos_tup,
                min_pos_rating,
                include_pure=True,
                include_all_roles=True,
            )
            extra = (
                self.active_export.rows_by_uid.get(r["uid"])
                if (use_export and self.active_export is not None)
                else None
            )
            values = dict(r)
            values.update(zip(_SUMMARY_COLS, _summary_values(eval_res)))
            values.update(dev_pct=dev.dev_probability, ga_dev_pct=dev.ga_dev_probability, proj_ca=dev.projected_ca)
            result = _result_row(values, eval_res["all_scores"], (), None, extra, True, loan_parent_club=lp_club)
            del result["role_scores"]
            result["strict_scores"] = strict_scores
            result["pos_ratings"] = pos_ratings
            if not privacy.get("hide_dev_pct"):
                _masked_detail = _is_player_masked(
                    r["club_uid"], r["loan_parent_club_uid"], self.managed_club_uid, privacy
                )
                _hid_attr_set = set(privacy.get("hide_hidden_attrs", ()))
                _hide_att = _masked_detail or bool(_hid_attr_set & {"prof", "amb"})
                _hide_dur = _masked_detail or ("inj" in _hid_attr_set)
                result["dev_detail"] = {
                    "attitude_score": None if _hide_att else dev.attitude_score,
                    "age_factor": dev.age_factor,
                    "durability_factor": None if _hide_dur else dev.durability_factor,
                    "work_rate": None if _masked_detail else dev.work_rate,
                    "natural_fitness": None if _masked_detail else dev.natural_fitness,
                    "personality_known": dev.personality_known,
                }
            return _apply_privacy_to_row(
                result,
                club_uid=r["club_uid"],
                loan_parent_uid=r["loan_parent_club_uid"],
                managed_uid=self.managed_club_uid,
                privacy=privacy,
                export_row=extra,
            )


def run_parity_tests() -> dict[str, Any]:
    import unittest
    loader = unittest.TestLoader()
    suite = loader.discover(str(LOGIC_DIR / "tests"), pattern="test_*.py")
    buf = io.StringIO()
    result = unittest.TextTestRunner(stream=buf, verbosity=2).run(suite)
    return {
        "ok": result.wasSuccessful(),
        "run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "output": buf.getvalue(),
    }


def render_app_html() -> str:
    return (UI_DIR / "index.html").read_text(encoding="utf-8")


def make_handler(
    state: AnalyzerState,
    server_ref: dict[str, Any],
) -> Any:
    from http import HTTPStatus
    from http.server import BaseHTTPRequestHandler
    activity_lock = server_ref["lock"]
    activity = server_ref["activity"]

    def _touch(*, clear_closing: bool = True) -> None:
        with activity_lock:
            activity["connected"] = True
            activity["last_seen"] = time.monotonic()
            if clear_closing:
                activity["closing_at"] = None

    def _begin_busy() -> None:
        with activity_lock:
            activity["busy"] += 1
            activity["connected"] = True
            activity["last_seen"] = time.monotonic()
            activity["closing_at"] = None

    def _end_busy() -> None:
        with activity_lock:
            activity["busy"] = max(0, activity["busy"] - 1)
            activity["last_seen"] = time.monotonic()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, obj: Any, status: int = 200) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except (TypeError, ValueError) as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if length < 0 or length > 64 * 1024 * 1024:
                raise ValueError("Request body size out of allowed bounds")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                obj = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("Invalid JSON request body") from exc
            if not isinstance(obj, dict):
                raise ValueError("JSON request body must be an object")
            return obj

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            _touch()
            try:
                if parsed.path == "/":
                    body = render_app_html().encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif parsed.path in ("/assets/app.css", "/assets/app.js"):
                    asset_name = "app.css" if parsed.path.endswith(".css") else "app.js"
                    mime = "text/css; charset=utf-8" if asset_name.endswith(".css") else "application/javascript; charset=utf-8"
                    data = (UI_DIR / asset_name).read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", mime)
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                elif parsed.path == "/api/ping":
                    upd = state.updates_status()
                    self._send_json({
                        "ok": True,
                        "exp_ver": state.exports_version(),
                        "has_updates": bool(upd.get("has_updates", False)),
                        "update_count": int(upd.get("update_count", 0)),
                    })
                elif parsed.path.startswith("/flag/") and parsed.path.endswith(".svg"):
                    code = parsed.path[len("/flag/") : -len(".svg")].upper()
                    data = _get_flag_svg_bytes(code)
                    if not data:
                        self.send_error(404)
                        return
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                elif parsed.path == "/api/init":
                    payload = state.status_payload(include_auto=True)
                    payload["can_pin"] = server_ref.get("win") is not None
                    payload["pinned"] = bool(server_ref.get("pinned", False))
                    payload["setup"] = state.setup_payload()
                    payload["updates"] = state.updates_status()
                    self._send_json(payload)
                elif parsed.path == "/api/updates":
                    self._send_json(state.updates_status())
                elif parsed.path == "/api/weighings":
                    self._send_json(state.weighings_payload())
                elif parsed.path == "/api/quick_filters":
                    self._send_json({"quick_filters": state.list_quick_filters()})
                elif parsed.path == "/api/setup":
                    self._send_json(state.setup_payload())
                elif parsed.path.startswith("/api/guide_slide/"):
                    raw_idx = parsed.path[len("/api/guide_slide/"):].strip()
                    if not (raw_idx.isascii() and raw_idx.isdigit()) or not (1 <= int(raw_idx) <= 6):
                        self._send_json({"error": "Invalid guide slide index"}, 404)
                        return
                    slide_path = SLIDES_DIR / f"{int(raw_idx)}.png"
                    if not slide_path.is_file():
                        self._send_json({"error": "Guide slide not found"}, 404)
                        return
                    data = slide_path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                elif parsed.path.startswith("/api/face/"):
                    raw_uid = parsed.path[len("/api/face/"):].strip()
                    if not (raw_uid.isascii() and raw_uid.isdigit()):
                        self.send_error(404)
                        return
                    face_path = state.resolve_face(int(raw_uid))
                    if face_path is None or not face_path.is_file():
                        self.send_error(404)
                        return
                    data = face_path.read_bytes()
                    mime = FACE_MIME.get(face_path.suffix.lower(), "application/octet-stream")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", mime)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                elif parsed.path == "/api/saves":
                    self._send_json(state.saves_payload())
                elif parsed.path == "/api/exports":
                    self._send_json(state.exports_payload())
                elif parsed.path == "/api/exports/watch":
                    qs = parse_qs(parsed.query)
                    since_ver = int(qs.get("since", ["0"])[0])
                    self._send_json(state.wait_exports_change(since_ver, timeout=25.0))
                elif parsed.path == "/api/player":
                    qs = parse_qs(parsed.query)
                    raw_uid_list = qs.get("uid")
                    if not raw_uid_list:
                        self._send_json({"error": "Missing uid parameter"}, 400)
                        return
                    try:
                        uid = int(raw_uid_list[0])
                    except ValueError:
                        self._send_json({"error": "Invalid uid parameter"}, 400)
                        return
                    view = qs.get("view", [""])[0]
                    detail = state.player_detail(uid, drawer=view if view in ("drawer", "raw") else "")
                    if detail is None:
                        self._send_json({"error": f"Player {uid} not found"}, 404)
                    else:
                        self._send_json(detail)
                else:
                    self._send_json({"error": "Not found"}, 404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/tab_closing":
                try:
                    final_view = self._read_json()
                    if final_view:
                        state.remember_view(final_view)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, 500)
                    return
                with activity_lock:
                    activity["closing_at"] = time.monotonic()
                self._send_json({"ok": True})
                return
            _begin_busy()
            try:
                payload = self._read_json()
                if parsed.path == "/api/query":
                    self._send_json(state.query(payload))
                elif parsed.path == "/api/view":
                    state.remember_view(payload)
                    self._send_json({"ok": True})
                elif parsed.path == "/api/config":
                    self._send_json(state.update_config(payload))
                elif parsed.path == "/api/weighings/export":
                    try:
                        res = state.export_weighing_preset(
                            payload.get("name", ""),
                            payload,
                            overwrite=bool(payload.get("overwrite", True)),
                        )
                    except (ValueError, OSError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res, 200 if res.get("ok") else 409)
                elif parsed.path == "/api/weighings/import":
                    try:
                        res = state.import_weighing_preset(
                            str(payload.get("name") or ""),
                            raw_data=payload.get("data") if isinstance(payload.get("data"), dict) else None,
                            save_copy_as=str(payload.get("save_copy_as") or ""),
                            persist=bool(payload.get("persist", True)),
                            profile=payload.get("profile"),
                        )
                    except (ValueError, FileNotFoundError, OSError, json.JSONDecodeError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res)
                elif parsed.path == "/api/weighings/delete":
                    try:
                        res = state.delete_weighing_preset(str(payload.get("name") or ""))
                    except (ValueError, OSError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res)
                elif parsed.path == "/api/quick_filters/save":
                    try:
                        res = state.save_quick_filter(
                            str(payload.get("name") or ""),
                            payload.get("data") if isinstance(payload.get("data"), dict) else {},
                            overwrite=bool(payload.get("overwrite", True)),
                        )
                    except (ValueError, OSError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res, 200 if res.get("ok") else 409)
                elif parsed.path == "/api/quick_filters/load":
                    try:
                        res = state.load_quick_filter(str(payload.get("name") or ""))
                    except (ValueError, FileNotFoundError, OSError, json.JSONDecodeError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res)
                elif parsed.path == "/api/quick_filters/rename":
                    try:
                        res = state.rename_quick_filter(
                            str(payload.get("old_name") or ""),
                            str(payload.get("new_name") or ""),
                            overwrite=bool(payload.get("overwrite", False)),
                        )
                    except (ValueError, FileNotFoundError, OSError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res, 200 if res.get("ok") else 409)
                elif parsed.path == "/api/quick_filters/delete":
                    try:
                        res = state.delete_quick_filter(str(payload.get("name") or ""))
                    except (ValueError, OSError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res)
                elif parsed.path == "/api/setup/save":
                    self._send_json(state.save_setup_config(payload))
                elif parsed.path == "/api/updates/check":
                    self._send_json(state.check_updates_now())
                elif parsed.path == "/api/updates/install_app":
                    self._send_json(state.install_app_update())
                elif parsed.path == "/api/updates/install_fmsave":
                    self._send_json(state.install_local_fmsave())
                elif parsed.path == "/api/updates/install_exporter":
                    self._send_json(state.install_local_exporter())
                elif parsed.path == "/api/updates/open_folder":
                    state.open_local_update_folder()
                    self._send_json({"ok": True})
                elif parsed.path == "/api/setup/browse_dir":
                    kind = str(payload.get("kind") or "games_dir")
                    titles = {
                        "games_dir": "Select Football Manager 27 Saves Folder (games)",
                        "fm_game_dir": "Select Football Manager 27 Install Folder",
                        "exports_dir": "Select CSV Exports Folder",
                        "facepack_dir": "Select Optional Player Facepack Folder",
                    }
                    initial = str(payload.get("initial_dir") or "").strip()
                    chosen = pick_folder(titles.get(kind, "Select Folder"), initial)
                    self._send_json({"path": chosen})
                elif parsed.path == "/api/setup/write_bepinex_cfg":
                    try:
                        res = state.write_bepinex_config(payload)
                    except (ValueError, OSError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res)
                elif parsed.path == "/api/setup/auto_install_bepinex":
                    try:
                        res = state.auto_install_bepinex(payload)
                    except (ValueError, OSError, RuntimeError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json(res)
                elif parsed.path == "/api/setup/install_view":
                    try:
                        with state._meta_lock:
                            cfg_for_view = dict(state.config)
                        if str(payload.get("games_dir") or "").strip():
                            cfg_for_view["games_dir"] = str(payload["games_dir"]).strip()
                        dst = install_uid_view(cfg_for_view)
                    except (ValueError, OSError) as exc:
                        self._send_json({"error": str(exc)}, 400)
                    else:
                        self._send_json({"ok": True, "installed_path": str(dst), "setup": state.setup_payload()})
                elif parsed.path == "/api/setup/open_folder":
                    target = str(payload.get("target") or "exports")
                    if target == "guide":
                        folder = GUIDE_DIR
                    elif target == "views":
                        VIEWS_DIR.mkdir(parents=True, exist_ok=True)
                        folder = VIEWS_DIR
                    elif target == "weighings":
                        EXPORTED_WEIGHINGS_DIR.mkdir(parents=True, exist_ok=True)
                        folder = EXPORTED_WEIGHINGS_DIR
                    elif target == "games":
                        with state._meta_lock:
                            cfg_snap = dict(state.config)
                        folder = resolve_games_dir(cfg_snap)
                    elif target == "fm_game":
                        with state._meta_lock:
                            fm_dir_cfg = state.config.get("fm_game_dir")
                        raw = str(payload.get("path") or fm_dir_cfg or "").strip()
                        if not raw:
                            self._send_json({"error": "No FM27 game folder configured yet."}, 400)
                            return
                        folder = resolve_app_path(raw)
                    else:
                        folder = resolve_exports_dir(state.config)
                    try:
                        open_folder_in_os(folder)
                    except Exception as exc:
                        self._send_json({"error": str(exc)}, 500)
                    else:
                        self._send_json({"ok": True, "path": str(folder)})
                elif parsed.path == "/api/load_save":
                    p_str = str(payload.get("path") or "").strip()
                    if p_str:
                        state.load_save(Path(p_str), include_stats=bool(payload.get("include_stats", True)))
                    else:
                        state.unload_save()
                    self._send_json(state.status_payload())
                elif parsed.path == "/api/set_export":
                    if isinstance(payload.get("paths"), list):
                        self._send_json(state.set_export_paths(payload["paths"]))
                    else:
                        self._send_json(state.set_export_path(payload.get("path")))
                elif parsed.path == "/api/delete_export_csv":
                    if self.headers.get_content_type() != "application/json":
                        self._send_json({"error": "Expected a JSON request."}, 415)
                    else:
                        try:
                            result = state.delete_export_csv(payload.get("path", ""))
                        except (ValueError, OSError) as exc:
                            self._send_json({"error": str(exc)}, 409)
                        else:
                            self._send_json(result)
                elif parsed.path == "/api/upload_export":
                    if isinstance(payload.get("files"), list):
                        items = [(str(f["filename"]), str(f["text"])) for f in payload["files"] if isinstance(f, dict)]
                        self._send_json(state.set_export_uploads(items))
                    else:
                        self._send_json(state.set_export_upload(payload["filename"], payload["text"]))
                elif parsed.path == "/api/verify":
                    self._send_json(run_parity_tests())
                elif parsed.path == "/api/export_csv":
                    all_roles = bool(payload.get("all_roles", False))
                    payload.pop("columns", None)  # The CSV has its own fixed column set.
                    res = state.query(payload, full_roles=all_roles)
                    out_csv = LOGIC_DIR / "out" / "players.csv"
                    currency = str(payload.get("currency", state.config.get("currency", "EUR")))
                    eur_rate = float(state.config.get("eur_per_gbp", core_analyze.EUR_PER_GBP))
                    extra_roles = [str(r).strip() for r in (payload.get("roles") or []) if str(r).strip()] if isinstance(payload.get("roles"), list) else []
                    core_analyze.write_csv(res["rows"], out_csv, all_roles, state.engine, currency, eur_rate, extra_roles)
                    data = out_csv.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                elif parsed.path == "/api/pin":
                    win = server_ref.get("win")
                    if win is None:
                        self._send_json({"error": "Pin window is only available in desktop window mode."}, 409)
                    else:
                        pinned = bool(payload.get("pinned", not server_ref.get("pinned", False)))
                        actual = _apply_window_on_top(win, pinned)
                        server_ref["pinned"] = actual
                        self._send_json({"ok": True, "can_pin": True, "pinned": actual})
                elif parsed.path == "/api/zoom":
                    win = server_ref.get("win")
                    if win is None:
                        self._send_json({"error": "Native zoom is only available in desktop window mode."}, 409)
                    else:
                        zoom_pct = _apply_window_zoom(win, server_ref, payload.get("zoom", 100))
                        self._send_json({"ok": True, "zoom": zoom_pct})
                elif parsed.path == "/api/shutdown":
                    state.stop_watches()
                    self._send_json({"ok": True})
                    def _stop() -> None:
                        win = server_ref.get("win")
                        server_ref["srv"].shutdown()
                        if win is not None:
                            try:
                                win.destroy()
                            except Exception:
                                pass
                    threading.Thread(target=_stop, daemon=True).start()
                elif parsed.path == "/api/profiles/save":
                    res = state.save_profile(
                        payload.get("name", ""),
                        payload.get("data", {}),
                        overwrite=bool(payload.get("overwrite", False)),
                    )
                    self._send_json(res, 200 if res.get("ok") else 409)
                elif parsed.path == "/api/profiles/load":
                    self._send_json(state.load_profile(payload.get("name", "")))
                elif parsed.path == "/api/profiles/rename":
                    res = state.rename_profile(
                        payload.get("old_name", ""),
                        payload.get("new_name", ""),
                        overwrite=bool(payload.get("overwrite", False)),
                    )
                    self._send_json(res, 200 if res.get("ok") else 409)
                elif parsed.path == "/api/profiles/delete":
                    self._send_json(state.delete_profile(payload.get("name", "")))
                elif parsed.path == "/api/profiles/set_default":
                    self._send_json(state.set_default_profile(payload.get("name")))
                else:
                    self._send_json({"error": "Not found"}, 404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)
            finally:
                _end_busy()

    return Handler


def _start_auto_exit_watchdog(server_ref: dict[str, Any]) -> threading.Event:
    stop_evt = threading.Event()
    activity_lock = server_ref["lock"]
    activity = server_ref["activity"]
    started_at = time.monotonic()

    def _watch() -> None:
        while not stop_evt.wait(0.5):
            now = time.monotonic()
            should_stop = False
            with activity_lock:
                if activity["busy"] > 0:
                    continue
                if activity["closing_at"] is not None and (now - activity["closing_at"]) >= 3.5:
                    should_stop = True
                elif activity["connected"] and (now - activity["last_seen"]) >= 25.0:
                    should_stop = True
                elif (not activity["connected"]) and (now - started_at) >= 60.0:
                    should_stop = True
            if should_stop:
                server_ref["srv"].shutdown()
                return

    threading.Thread(target=_watch, daemon=True).start()
    return stop_evt


def _clamp_zoom(val: Any) -> int:
    try:
        return max(25, min(300, int(round(float(val)))))
    except (TypeError, ValueError):
        return 100


def _invoke_on_window(win: Any, fn: Callable[[Any], None]) -> bool:
    """Run fn(form) on the WinForms UI thread when pywebview BrowserView exists."""
    gui = getattr(win, "gui", None)
    uid = getattr(win, "uid", None)
    if gui is None or not uid or not hasattr(gui, "BrowserView"):
        return False
    form = gui.BrowserView.instances.get(uid)
    if form is None:
        return False
    if getattr(form, "InvokeRequired", False):
        from System import Func, Type

        form.Invoke(Func[Type](lambda: fn(form)))
    else:
        fn(form)
    return True


def _apply_window_on_top(win: Any, pinned: bool) -> bool:
    """Marshal pywebview on_top changes onto the WinForms UI thread when needed."""
    def _set(_form: Any) -> None:
        win.on_top = pinned

    if not _invoke_on_window(win, _set):
        win.on_top = pinned
    return bool(win.on_top)


def _prune_zoom_echoes(server_ref: dict[str, Any], now: float) -> list[tuple[int, float]]:
    echoes = [item for item in server_ref.get("_zoom_echoes", ()) if item[1] >= now]
    server_ref["_zoom_echoes"] = echoes
    return echoes


def _apply_window_zoom(win: Any, server_ref: dict[str, Any], zoom_pct: Any) -> int:
    """Apply WebView2 ZoomFactor (%) cleanly on the WinForms UI thread."""
    clamped = _clamp_zoom(zoom_pct)
    factor = clamped / 100.0
    server_ref["zoom_pct"] = clamped

    def _set(form: Any) -> None:
        wv = getattr(form, "webview", None)
        if wv is not None:
            echoes = _prune_zoom_echoes(server_ref, time.monotonic())
            echoes.append((clamped, time.monotonic() + 0.5))
            wv.ZoomFactor = factor

    _invoke_on_window(win, _set)
    return clamped


def _apply_webview2_low_memory(wv: Any) -> None:
    """Switch Edge WebView2 into Microsoft's built-in Low memory target level & disable unused Edge services."""
    try:
        cwv = getattr(wv, "CoreWebView2", None)
        if cwv is None:
            return
        from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel

        if hasattr(cwv, "MemoryUsageTargetLevel"):
            cwv.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Low
        settings = getattr(cwv, "Settings", None)
        if settings is not None:
            for prop in (
                "IsGeneralAutofillEnabled",
                "IsPasswordAutosaveEnabled",
                "IsPinchZoomEnabled",
                "IsReputationCheckingRequired",
            ):
                if hasattr(settings, prop):
                    try:
                        setattr(settings, prop, False)
                    except Exception:
                        pass
    except Exception:
        pass


def _attach_zoom_listener(win: Any, server_ref: dict[str, Any]) -> None:
    """Sync native Ctrl+Wheel / Ctrl+± WebView2 zoom and enable WebView2 Low-Memory mode on WinForms UI thread."""
    def _bind(form: Any) -> None:
        wv = getattr(form, "webview", None)
        if wv is None:
            return
        _apply_webview2_low_memory(wv)
        if hasattr(wv, "CoreWebView2InitializationCompleted"):
            try:
                wv.CoreWebView2InitializationCompleted += lambda _s, _a: _apply_webview2_low_memory(wv)
            except Exception:
                pass
        if hasattr(form, "Deactivate"):
            try:
                def _on_deactivate(_sender: Any, _args: Any) -> None:
                    _apply_webview2_low_memory(wv)
                    threading.Thread(target=_trim_working_set, daemon=True).start()

                form.Deactivate += _on_deactivate
            except Exception:
                pass
        if not hasattr(wv, "ZoomFactorChanged"):
            return
        init_pct = _clamp_zoom(server_ref.get("zoom_pct", 100))
        if init_pct != 100:
            _prune_zoom_echoes(server_ref, time.monotonic()).append((init_pct, time.monotonic() + 0.5))
            wv.ZoomFactor = init_pct / 100.0

        def _on_zoom_changed(sender: Any, _args: Any) -> None:
            try:
                pct = _clamp_zoom(round(float(sender.ZoomFactor) * 100))
            except Exception:
                return
            echoes = _prune_zoom_echoes(server_ref, time.monotonic())
            for idx, (epct, _) in enumerate(echoes):
                if epct == pct:
                    server_ref["_zoom_echoes"] = echoes[idx + 1 :]
                    return
            if pct == server_ref.get("zoom_pct"):
                return
            server_ref["zoom_pct"] = pct

            def _push() -> None:
                try:
                    win.evaluate_js(f"window.__syncNativeZoom && window.__syncNativeZoom({pct})")
                except Exception:
                    pass

            threading.Thread(target=_push, daemon=True).start()

        wv.ZoomFactorChanged += _on_zoom_changed

    _invoke_on_window(win, _bind)


def _run_desktop_window(
    state: AnalyzerState,
    srv: _DaemonThreadingServer,
    server_ref: dict[str, Any],
    url: str,
) -> bool:
    """Open the UI in a pywebview window; return False if pywebview fails before showing."""
    if os.name == "nt":
        os.environ.setdefault(
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
            "--disable-extensions --disable-component-update --disable-background-networking "
            "--disable-sync --disable-gpu-shader-disk-cache --renderer-process-limit=1 "
            "--js-flags=--max-old-space-size=128",
        )
    try:
        import webview
    except ImportError:
        return False

    opened = threading.Event()
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        win = webview.create_window(
            "FMPY27",
            url=url,
            width=1400,
            height=860,
            min_size=(840, 560),
            background_color="#040608",
            text_select=True,
            zoomable=True,
        )
    except Exception:
        return False
    if win is None:
        return False

    server_ref["win"] = win
    server_ref["pinned"] = False
    server_ref["zoom_pct"] = _clamp_zoom((state.active_view or {}).get("zoom", 100))

    def _on_shown() -> None:
        opened.set()
        _attach_zoom_listener(win, server_ref)

    if hasattr(win, "events") and hasattr(win.events, "shown"):
        win.events.shown += _on_shown

    srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
    server_ref["srv_thread"] = srv_thread
    srv_thread.start()
    gui = "edgechromium" if os.name == "nt" else None
    keep_serving = False
    try:
        webview.start(gui=gui, private_mode=True)
    except Exception:
        if not opened.is_set():
            keep_serving = True
            return False
        raise
    finally:
        server_ref.pop("win", None)
        if not keep_serving:
            state.stop_watches()
            srv.shutdown()
            srv_thread.join(timeout=2.0)
            server_ref.pop("srv_thread", None)
    return True


def _import_save_to_db_inproc(
    p: Path,
    source_key: str,
    include_stats: bool,
    config: dict[str, Any],
    *,
    parser_mode: str | None = None,
) -> tuple[Any, int, int | None, str, int | None]:
    reader = fmsave if not (isinstance(fmsave, _LazyFmsaveProxy) and fmsave.open is _LazyFmsaveProxy.open) else core_analyze.fmsave
    info, count, managed_uid, club_name, nation_id, _used = _save_importer.import_save(
        p,
        source_key,
        include_stats,
        config,
        SAVE_DB_PATH,
        reader=reader,
        parser_mode=parser_mode,
    )
    return info, count, managed_uid, club_name, nation_id


def _run_qt_desktop(state: AnalyzerState) -> bool:
    """Launch the native PySide6 desktop window directly against AnalyzerState (no browser / no WebView2)."""
    try:
        from qt_ui import run_qt_app
    except ImportError:
        return False
    run_qt_app(state)
    return True


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else argv
    if len(raw_argv) >= 3 and raw_argv[0] == "--build-save-db":
        return _save_importer.main([raw_argv[1], raw_argv[2], str(SAVE_DB_PATH), *raw_argv[3:]])

    parser = argparse.ArgumentParser(description="FM27 Self-Contained Analyzer UI")
    parser.add_argument("--save", help="Optional .fm save file override")
    parser.add_argument("--port", type=int, default=0, help="Local port (0 = auto free port)")
    parser.add_argument("--no-browser", action="store_true", help="Run headless HTTP server without opening any UI window")
    parser.add_argument("--foreground", action="store_true", help="Run attached to terminal without auto-exit")
    parser.add_argument("--auto-exit", action="store_true", help="Close cleanly when the desktop window exits")
    args = parser.parse_args(argv)

    if args.save and not args.auto_exit:
        print("Loading FM27 save into memory...")
    state = AnalyzerState(save_override=args.save)
    state.start_session_stats()
    state.start_export_watcher()
    state.start_startup_update_check()

    if not args.no_browser:
        try:
            if _run_qt_desktop(state):
                return 0
            print(
                "[FMPY27] Native PySide6 desktop UI is not installed in logic/.venv. "
                "Run app.py to install required libraries (PySide6-Essentials, fmsave).",
                file=sys.stderr,
            )
            return 1
        except KeyboardInterrupt:
            return 0
        finally:
            state.stop_watches()
            state.close()

    server_ref: dict[str, Any] = {
        "lock": threading.Lock(),
        "activity": {
            "connected": False,
            "last_seen": time.monotonic(),
            "closing_at": None,
            "busy": 0,
        },
    }
    srv = _DaemonThreadingServer(("127.0.0.1", args.port), make_handler(state, server_ref))
    server_ref["srv"] = srv
    actual_port = srv.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    if not args.auto_exit:
        loaded_msg = f"{state._player_count:,} players loaded" if state.save_path else "no save loaded yet"
        print(f"UI ready at {url} ({loaded_msg}).")

    watchdog_stop: threading.Event | None = None
    try:
        if args.auto_exit and not args.foreground:
            watchdog_stop = _start_auto_exit_watchdog(server_ref)
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if watchdog_stop is not None:
            watchdog_stop.set()
        srv.server_close()
        state.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
