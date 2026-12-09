# language: Python 3.14, file: analyze.py, target: Self-contained FM27 analyzer CLI and single-file HTML report builder
from __future__ import annotations

import argparse
import csv
import html
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import warnings
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from dev import DevProjection, compute_development
from dwrs import ATTR_NAMES, DwrsEngine
from exporter_io import ExportedFilter, find_latest_export, load_export, player_export_id
from setup_helper import resolve_exports_dir, resolve_games_dir


class _LazyFmsaveModule:
    """Lazy proxy deferring heavy fmsave import (+20.4 MB) until a raw .fm save is actually opened."""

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
        patch_fmsave_closing_header()
        return _real_fmsave.open(path, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        import fmsave as _real_fmsave
        patch_fmsave_closing_header()
        return getattr(_real_fmsave, name)


fmsave: Any = _LazyFmsaveModule()


def patch_fmsave_closing_header() -> None:
    """Recover player/staff unique_ids when FM27 recycles person slots out of ascending UID order."""
    try:
        from fmsave.readers import player_scan, players, staff
    except Exception:
        return
    orig = getattr(player_scan, "closing_person_header", None)
    # fmsave >= 0.14.1 ships native out-of-order UID recovery with ClosingPersonHeader(*, allocated_uid_minimum).
    if orig is None or hasattr(player_scan, "ClosingPersonHeader") or getattr(orig, "_fm_analyzer_patched", False):
        return
    header_struct = getattr(player_scan, "_CLOSING_HEADER", None) or struct.Struct("<III")
    last_person_id = getattr(player_scan, "_LAST_PERSON_ID", 0xFFFFFFFF)
    missing_ref = getattr(player_scan, "MISSING_REFERENCE", 0xFFFFFFFF)

    def _closing_person_header_with_fallback(
        game_db: bytes,
        person_id: int,
        search_start: int,
        search_end: int,
        uid_floor: int,
        uid_ceiling: int | None,
    ) -> tuple[int, int] | None:
        strict = orig(game_db, person_id, search_start, search_end, uid_floor, uid_ceiling)
        if strict is not None or person_id >= last_person_id:
            return strict
        needle = struct.pack("<I", person_id + 1)
        last_start = len(game_db) - header_struct.size
        find = game_db.find
        found: tuple[int, int] | None = None
        hit = find(needle, search_start, search_end)
        while 0 <= hit <= last_start:
            _, uid, uid_copy = header_struct.unpack_from(game_db, hit)
            if uid == uid_copy and uid != missing_ref and uid > 0:
                if found is not None:
                    return None
                found = (hit, uid)
            hit = find(needle, hit + 1, search_end)
        return found

    _closing_person_header_with_fallback._fm_analyzer_patched = True  # type: ignore[attr-defined]
    player_scan.closing_person_header = _closing_person_header_with_fallback
    if hasattr(players, "closing_person_header"):
        players.closing_person_header = _closing_person_header_with_fallback
    if hasattr(staff, "closing_person_header"):
        staff.closing_person_header = _closing_person_header_with_fallback


ROOT = Path(__file__).resolve().parent


def default_universal_config() -> dict[str, Any]:
    """Return a clean, OS-neutral, uninitialized config for fresh clones/releases."""
    return {
        "initialized": False,
        "save_path": "",
        "exports_dir": "logic/exports",
        "games_dir": "",
        "fm_game_dir": "",
        "facepack_dir": "",
        "bepinex_hotkey": "F8",
        "save_parser_mode": "rust",
        "save_parser_auto_switched": False,
        "save_parser_auto_reason": "",
        "ui": {
            "theme": "oled",
            "accent": "#58a6ff",
            "density": "comfortable",
            "high_contrast": False,
            "height_unit": "cm",
        },
        "currency": "EUR",
        "eur_per_gbp": 1.1641,
        "default_profile": "",
        "drawer_wage_period": "yearly",
        "dwrs": {
            "rating_mode": "strict",
            "role_share": 0.33,
            "gk_role_share": 0.2,
            "key_factor": 1.5,
            "preferable_factor": 1.2,
            "cutoff_pp": 4,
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
            "age_factors": {
                "15": 1.0, "16": 1.0, "17": 1.0, "18": 1.0,
                "19": 0.92, "20": 0.84, "21": 0.72, "22": 0.50,
                "23": 0.34, "24": 0.18, "25": 0.09, "26": 0.04,
                "27": 0.015, "28": 0.008,
            },
            "post_peak_age_factor": 0.01,
        },
        "privacy": {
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
        },
    }


def load_config(path: Path) -> dict[str, Any]:
    base = default_universal_config()
    if not path.is_file():
        return base
    try:
        with open(path, encoding="utf-8") as f:
            loaded = json.load(f)
    except (OSError, ValueError):
        return base
    if not isinstance(loaded, dict):
        return base
    for k, v in loaded.items():
        if k in ("ui", "dwrs", "development", "privacy") and isinstance(v, dict) and isinstance(base.get(k), dict):
            merged_sub = dict(base[k])
            merged_sub.update(v)
            base[k] = merged_sub
        else:
            base[k] = v
    return base


def _open_shared_read(path: str, flags: int) -> int:
    # Allow FM to write to the file or move it aside while we copy its bytes.
    import _winapi
    import msvcrt

    share_read_write_delete = 0x1 | 0x2 | 0x4
    handle = _winapi.CreateFile(path, _winapi.GENERIC_READ, share_read_write_delete,
                                0, _winapi.OPEN_EXISTING, 0, 0)
    try:
        return msvcrt.open_osfhandle(handle, flags)
    except OSError:
        _winapi.CloseHandle(handle)
        raise


@contextmanager
def save_snapshot(path: Path) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="fm-analyzer-") as folder:
        snapshot = Path(folder) / path.name
        opener = _open_shared_read if os.name == "nt" else None
        with open(path, "rb", opener=opener) as source, snapshot.open("xb") as dest:
            before = os.fstat(source.fileno())
            shutil.copyfileobj(source, dest, length=1024 * 1024)
        after = path.stat()
        if (not os.path.samestat(before, after) or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns):
            raise OSError(f"Save changed while copying: {path}. Reload it after FM finishes saving.")
        yield snapshot


_MEM_SAVE_BUFFERS: dict[int, bytes] = {}
_MEM_SAVE_LOCK = threading.Lock()
_MEM_PATCH_INSTALLED = False


def _install_mem_open_verified() -> bool:
    global _MEM_PATCH_INSTALLED
    with _MEM_SAVE_LOCK:
        if _MEM_PATCH_INSTALLED:
            return True
        try:
            import io
            import fmsave._container as _fc
            import fmsave._save as _fs
        except Exception:
            return False
        orig = getattr(_fc, "open_verified", None)
        if orig is None:
            return False

        @contextmanager
        def _patched_open_verified(container_index: Any) -> Iterator[Any]:
            with _MEM_SAVE_LOCK:
                buf = _MEM_SAVE_BUFFERS.get(id(container_index))
            if buf is not None:
                bio = io.BytesIO(buf)
                try:
                    yield bio
                finally:
                    bio.close()
                return
            with orig(container_index) as f:
                yield f

        _fc.open_verified = _patched_open_verified
        if hasattr(_fs, "open_verified"):
            _fs.open_verified = _patched_open_verified
        _MEM_PATCH_INSTALLED = True
        return True


def _build_mem_save(path: Path) -> tuple[Any, Any]:
    """Read .fm bytes straight into RAM (0 temp disk writes) and return (Save, ContainerIndex)."""
    from types import MappingProxyType
    import fmsave._container as _fc
    import fmsave._save as _fs
    from fmsave._errors import CorruptSaveError, NotAFmSaveError

    patch_fmsave_closing_header()
    if not _install_mem_open_verified():
        raise RuntimeError("fmsave in-memory container hook unavailable")

    opener = _open_shared_read if os.name == "nt" else None
    with open(path, "rb", opener=opener) as source:
        before = os.fstat(source.fileno())
        raw = source.read()
    after = path.stat()
    if (
        not os.path.samestat(before, after)
        or before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
    ):
        raise OSError(f"Save changed while reading: {path}. Reload it after FM finishes saving.")

    save_path = path.absolute()
    file_name = save_path.name
    file_size = len(raw)
    effective_limits = _fc.ContainerLimits()
    header = raw[: _fc.HEADER_SIZE]
    if len(header) < len(_fc.FILE_MAGIC) or header[: len(_fc.FILE_MAGIC)] != _fc.FILE_MAGIC:
        raise NotAFmSaveError(f"{file_name} is not a Football Manager save")
    if len(header) < _fc.HEADER_SIZE:
        raise CorruptSaveError(f"{file_name} is too short to be a save. {_fc.RETRY_HINT}")
    trailer_offset = _fc.TRAILER_POINTER_AT + _fc.read_u64(header, _fc.TRAILER_POINTER_AT)
    if not _fc.HEADER_SIZE <= trailer_offset < file_size - _fc.TRAILER_HEADER_SIZE:
        raise CorruptSaveError(f"{file_name}: the save directory is missing. {_fc.RETRY_HINT}")
    if file_size - trailer_offset - _fc.TRAILER_HEADER_SIZE > _fc.MAX_TRAILER_COMPRESSED_BYTES:
        raise CorruptSaveError(
            f"{file_name}: the save directory is implausibly large. {_fc.RETRY_HINT}"
        )
    trailer_bytes = raw[trailer_offset:file_size]
    if trailer_bytes[: len(_fc.FILE_MAGIC)] != _fc.FILE_MAGIC:
        raise CorruptSaveError(f"{file_name}: the save directory is damaged. {_fc.RETRY_HINT}")
    trailer_payload = _fc.decompress_frame(
        trailer_bytes[_fc.TRAILER_HEADER_SIZE :],
        expected_size=None,
        cap=_fc.MAX_TRAILER_DECOMPRESSED_BYTES,
        what="the save directory",
        file_name=file_name,
    )
    save_name, entries = _fc.parse_directory(trailer_payload, file_name)
    _fc.validate_entries(entries, trailer_offset, effective_limits, file_name, file_size)
    sections = {entry.name: entry for entry in entries if entry.is_section}
    if len(sections) != sum(entry.is_section for entry in entries):
        raise CorruptSaveError(f"{file_name}: the save directory lists a section twice")
    idx = _fc.ContainerIndex(
        path=save_path,
        fingerprint=_fc.Fingerprint(
            file_size=file_size,
            mtime_ns=before.st_mtime_ns,
            header_digest=_fc.trailer_digest(header, trailer_bytes),
        ),
        save_name=save_name,
        trailer_offset=trailer_offset,
        entries=entries,
        sections=MappingProxyType(sections),
        regions=MappingProxyType(_fc.build_regions(entries, trailer_offset, file_name)),
        limits=effective_limits,
    )
    with _MEM_SAVE_LOCK:
        _MEM_SAVE_BUFFERS[id(idx)] = raw
    try:
        read_meta = getattr(_fs, "read_save_metadata", None)
        if callable(read_meta):
            info, simulation_date = read_meta(idx)
            save = _fs.Save(idx, info, strict=False, _simulation_date=simulation_date)
        else:
            info = _fs.read_save_info(idx)
            save = _fs.Save(idx, info, strict=False)
    except BaseException:
        with _MEM_SAVE_LOCK:
            _MEM_SAVE_BUFFERS.pop(id(idx), None)
        raise
    return save, idx


@contextmanager
def open_save_in_memory(path: Path, reader: Any = fmsave) -> Iterator[Any]:
    """Open a .fm save from RAM with 0 temp disk writes, falling back to save_snapshot on mocks or API shifts."""
    is_real_fmsave = (
        reader is fmsave
        or getattr(reader, "__name__", "") == "fmsave"
    )
    if is_real_fmsave:
        idx = None
        try:
            save, idx = _build_mem_save(path)
        except (OSError,):
            raise
        except Exception as exc:
            # Propagate real fmsave format errors; fall back to disk snapshot only if fmsave internals shifted.
            if type(exc).__module__.startswith("fmsave"):
                raise
            with save_snapshot(path) as snapshot, reader.open(snapshot) as save_fb:
                yield save_fb
            return
        try:
            with save:
                yield save
        finally:
            if idx is not None:
                with _MEM_SAVE_LOCK:
                    _MEM_SAVE_BUFFERS.pop(id(idx), None)
        return

    with save_snapshot(path) as snapshot, reader.open(snapshot) as save_fb:
        yield save_fb


def resolve_save_path(cli_save: str | None, cfg: dict[str, Any]) -> Path:
    if cli_save:
        p = Path(cli_save).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"Save file not found: {p}")
        return p
    cfg_save = str(cfg.get("save_path", "")).strip()
    if cfg_save:
        p = Path(cfg_save).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"Configured save_path not found: {p}")
        return p
    games_dir = resolve_games_dir(cfg)
    saves_with_mt: list[tuple[float, Path]] = []
    for x in games_dir.glob("*.fm"):
        try:
            saves_with_mt.append((x.stat().st_mtime, x))
        except OSError:
            continue
    saves_with_mt.sort(key=lambda t: t[0], reverse=True)
    if not saves_with_mt:
        raise FileNotFoundError(f"No .fm save files found in {games_dir}. Pass --save PATH.")
    return saves_with_mt[0][1]


def matches_pos_filter(positions: list[str], pos_query: str) -> bool:
    q = pos_query.strip().upper().replace(" ", "")
    if not q:
        return True
    shorthand_map = {
        "ST": "ST(C)",
        "DC": "D(C)",
        "DL": "D(L)",
        "DR": "D(R)",
        "WBL": "WB(L)",
        "WBR": "WB(R)",
        "MC": "M(C)",
        "ML": "M(L)",
        "MR": "M(R)",
        "AMC": "AM(C)",
        "AML": "AM(L)",
        "AMR": "AM(R)",
    }
    target = shorthand_map.get(q)
    if target is not None:
        return any(target == p.upper().replace(" ", "") for p in positions)
    if "(" in q:
        return any(q == p.upper().replace(" ", "") for p in positions)
    for pos in positions:
        norm = pos.upper().replace(" ", "")
        base = norm.split("(", 1)[0]
        if q == norm or q == base:
            return True
    return False


_SHORT_POS_TO_CANON: dict[str, str] = {
    "GK": "GK",
    "DL": "D (L)", "DC": "D (C)", "DR": "D (R)",
    "WBL": "WB (L)", "WBR": "WB (R)",
    "DM": "DM",
    "ML": "M (L)", "MC": "M (C)", "MR": "M (R)",
    "AML": "AM (L)", "AMC": "AM (C)", "AMR": "AM (R)",
    "ST": "ST (C)", "STC": "ST (C)",
}
_CANON_POS_BY_COMPACT: dict[str, str] = {
    "GK": "GK",
    "D(L)": "D (L)", "D(C)": "D (C)", "D(R)": "D (R)",
    "WB(L)": "WB (L)", "WB(R)": "WB (R)",
    "DM": "DM",
    "M(L)": "M (L)", "M(C)": "M (C)", "M(R)": "M (R)",
    "AM(L)": "AM (L)", "AM(C)": "AM (C)", "AM(R)": "AM (R)",
    "ST(C)": "ST (C)",
}
_BASE_GROUP_TO_CANON: dict[str, tuple[str, ...]] = {
    "D": ("D (L)", "D (C)", "D (R)"),
    "WB": ("WB (L)", "WB (R)"),
    "M": ("M (L)", "M (C)", "M (R)"),
    "AM": ("AM (L)", "AM (C)", "AM (R)"),
}
_MULTI_POS_COMPACT_RE = re.compile(r"^(D|WB|M|AM|ST)\(([RLC]+)\)$")


def parse_position_specs(raw: str | Iterable[str], *, default_min: int = 15) -> dict[str, int]:
    """Parse canonical, shorthand, compact, or FM multi-position specs into {canonical_pos: min_rating}.

    Supports e.g. 'D (C):18', 'd (c):18', 'D(C):15', 'DC', 'STC', 'D (RL)', 'AM (RLC):15', 'WB (RL)'.
    Rejects invalid ':rating' suffixes (<1, >20, or non-integer) consistently. Merges duplicates via min().
    """
    if isinstance(raw, str):
        tokens = raw.split(",")
    else:
        tokens = list(raw or ())
    def_mv = max(1, min(20, int(default_min)))
    out: dict[str, int] = {}
    for raw_tok in tokens:
        tok = str(raw_tok or "").strip()
        if not tok:
            continue
        mv = def_mv
        lbl = tok
        if ":" in tok:
            left, right = tok.rsplit(":", 1)
            r_s = right.strip()
            try:
                parsed_v = int(r_s)
            except ValueError:
                continue
            if not (1 <= parsed_v <= 20):
                continue
            lbl = left.strip()
            mv = parsed_v
        if not lbl:
            continue
        compact = re.sub(r"\s+", "", lbl).upper()
        matched: list[str] = []
        if compact in _CANON_POS_BY_COMPACT:
            matched.append(_CANON_POS_BY_COMPACT[compact])
        elif compact in _SHORT_POS_TO_CANON:
            matched.append(_SHORT_POS_TO_CANON[compact])
        elif compact in _BASE_GROUP_TO_CANON:
            matched.extend(_BASE_GROUP_TO_CANON[compact])
        else:
            m = _MULTI_POS_COMPACT_RE.match(compact)
            if m:
                grp, sides = m.group(1), m.group(2)
                for side in ("L", "C", "R"):
                    if side in sides:
                        ck = f"{grp}({side})"
                        if ck in _CANON_POS_BY_COMPACT:
                            matched.append(_CANON_POS_BY_COMPACT[ck])
        for canon in matched:
            out[canon] = min(out[canon], mv) if canon in out else mv
    return out


NATION_CODES: dict[int, str] = {
    0: "ALG", 1: "ANG", 2: "BEN", 3: "BOT", 4: "BFA", 5: "BDI", 6: "CMR", 7: "CPV", 8: "CTA",
    9: "CHA", 10: "DJI", 11: "EGY", 12: "EQG", 13: "ETH", 14: "GAB", 15: "GAM", 16: "GHA", 17: "GUI",
    18: "GNB", 19: "CIV", 20: "KEN", 21: "LES", 22: "LBR", 23: "LBY", 24: "MAD", 25: "MWI", 26: "MLI",
    27: "MTN", 28: "MRI", 29: "MAR", 30: "MOZ", 31: "NAM", 32: "NIG", 33: "NGA", 34: "RWA", 35: "STP",
    36: "SEN", 37: "SEY", 38: "SLE", 39: "SOM", 40: "RSA", 41: "SDN", 42: "SWZ", 43: "TAN", 44: "CGO", 45: "TOG",
    46: "TUN", 47: "UGA", 48: "COD", 49: "ZAM", 50: "ZIM", 51: "AFG", 52: "BHR", 53: "BAN", 54: "BRU", 55: "CHN",
    56: "HKG", 57: "IND", 58: "IDN", 59: "IRN", 60: "IRQ", 61: "JPN", 62: "JOR", 63: "CAM", 64: "KAZ",
    65: "KUW", 66: "KGZ", 67: "LAO", 68: "LBN", 69: "MAC", 70: "MAS", 71: "MDV", 72: "MYA", 73: "NEP", 74: "PRK",
    75: "OMA", 76: "PAK", 77: "QAT", 78: "KSA", 79: "SGP", 80: "KOR", 81: "SRI",
    82: "SYR", 83: "TPE", 84: "TJK", 85: "THA", 86: "PHI", 87: "TKM", 88: "UAE", 89: "UZB",
    90: "VIE", 91: "YEM", 92: "ATG", 93: "ARU", 94: "BRB", 95: "BLZ", 96: "BER", 97: "CAN", 98: "CAY", 99: "CRC",
    100: "CUB", 101: "DMA", 102: "SLV", 103: "GRN", 104: "GUA", 105: "GUY", 106: "HAI",
    107: "HON", 108: "JAM", 109: "MEX", 110: "CUW", 111: "NCA", 112: "PAN", 113: "PUR",
    114: "LCA", 115: "SKN", 116: "VIN", 117: "SUR", 118: "BAH", 119: "TRI", 120: "USA",
    126: "ALB", 127: "AND", 128: "ARM", 129: "AUT", 130: "AZE", 131: "BEL", 132: "BLR", 133: "BIH", 134: "BUL",
    135: "CRO", 136: "CYP", 137: "CZE", 138: "DEN", 139: "ENG", 140: "EST", 141: "FRO", 142: "FIN",
    143: "FRA", 144: "GEO", 145: "GER", 146: "GRE", 147: "HUN", 148: "ISL",
    149: "ISR", 150: "ITA", 151: "LVA", 152: "LIE", 153: "LTU", 154: "LUX",
    155: "MKD", 156: "MLT", 157: "MDA", 158: "NED", 159: "NIR", 160: "NOR", 161: "POL", 162: "POR",
    163: "IRL", 164: "ROU", 165: "RUS", 166: "SMR", 167: "SCO", 168: "SVK",
    169: "SVN", 170: "ESP", 171: "SWE", 172: "SUI", 173: "TUR", 174: "UKR",
    175: "WAL", 176: "SRB", 177: "AUS", 178: "COK", 179: "FIJ", 180: "NZL", 181: "PNG", 182: "SOL", 183: "TAH",
    184: "TGA", 185: "VAN", 186: "SAM", 187: "ARG", 188: "BOL",
    189: "BRA", 190: "CHI", 191: "COL", 192: "ECU", 193: "PAR", 194: "PER",
    195: "URU", 196: "VEN", 197: "PLE", 200: "BSQ",
    201: "ASA", 202: "MNG", 203: "GUM", 204: "ERI", 205: "AIA", 206: "VGB", 207: "MSR", 208: "VIR", 209: "TCA",
    210: "NCL", 211: "BHU", 212: "DOM", 216: "GIB", 217: "BOE",
    219: "KOS", 225: "GUF", 226: "GLP", 227: "MTQ", 228: "SXM", 229: "SMN", 230: "REU",
    231: "MYT", 234: "COM", 236: "TLS", 238: "MON", 239: "ZAN", 240: "SSD", 243: "NMI", 244: "TUV", 247: "MNE",
}


FIFA_TO_ISO2: dict[str, str] = {
    "ALG": "DZ", "ANG": "AO", "BEN": "BJ", "BOT": "BW", "BFA": "BF", "BDI": "BI", "CMR": "CM", "CPV": "CV", "CTA": "CF",
    "CHA": "TD", "DJI": "DJ", "EGY": "EG", "EQG": "GQ", "ETH": "ET", "GAB": "GA", "GAM": "GM", "GHA": "GH", "GUI": "GN", "GNB": "GW",
    "CIV": "CI", "KEN": "KE", "LES": "LS", "LBR": "LR", "LBY": "LY", "MAD": "MG", "MWI": "MW", "MLI": "ML", "MTN": "MR", "MRI": "MU",
    "MAR": "MA", "MOZ": "MZ", "NAM": "NA", "NIG": "NE", "NGA": "NG", "RWA": "RW", "STP": "ST", "SEN": "SN", "SEY": "SC", "SLE": "SL", "SOM": "SO",
    "RSA": "ZA", "SDN": "SD", "SWZ": "SZ", "TAN": "TZ", "CGO": "CG", "TOG": "TG", "TUN": "TN", "UGA": "UG", "COD": "CD", "ZAM": "ZM", "ZIM": "ZW",
    "AFG": "AF", "BHR": "BH", "BAN": "BD", "BRU": "BN", "CHN": "CN", "HKG": "HK", "IND": "IN", "IDN": "ID", "IRN": "IR", "IRQ": "IQ", "JPN": "JP",
    "JOR": "JO", "CAM": "KH", "KAZ": "KZ", "KUW": "KW", "KGZ": "KG", "LAO": "LA", "LBN": "LB", "MAC": "MO", "MAS": "MY", "MDV": "MV", "MYA": "MM", "NEP": "NP", "PRK": "KP",
    "OMA": "OM", "PAK": "PK", "QAT": "QA", "KSA": "SA", "SGP": "SG", "KOR": "KR", "SRI": "LK", "SYR": "SY", "TPE": "TW", "TJK": "TJ", "THA": "TH", "PHI": "PH", "TKM": "TM", "UAE": "AE", "UZB": "UZ",
    "FRA": "FR", "VIE": "VN", "NCA": "NI", "REU": "RE", "MYT": "YT", "YEM": "YE", "ATG": "AG", "ARU": "AW", "BRB": "BB", "BLZ": "BZ", "BER": "BM", "CAN": "CA", "CAY": "KY", "CRC": "CR", "CUB": "CU", "DMA": "DM",
    "SLV": "SV", "GRN": "GD", "GUA": "GT", "GUY": "GY", "HAI": "HT", "HON": "HN",
    "JAM": "JM", "MEX": "MX", "CUW": "CW", "ESP": "ES", "PAN": "PA", "PUR": "PR", "LCA": "LC", "SKN": "KN", "VIN": "VC", "SUR": "SR", "BAH": "BS", "TRI": "TT", "USA": "US",
    "ALB": "AL", "AND": "AD", "ARM": "AM", "AUT": "AT", "AZE": "AZ", "BEL": "BE", "BLR": "BY", "BIH": "BA",
    "BUL": "BG", "CRO": "HR", "CYP": "CY", "CZE": "CZ", "DEN": "DK", "EST": "EE", "FRO": "FO", "FIN": "FI", "GEO": "GE", "GER": "DE",
    "GRE": "GR", "HUN": "HU", "ISL": "IS", "ISR": "IL", "ITA": "IT", "LVA": "LV", "LIE": "LI", "LTU": "LT",
    "LUX": "LU", "MKD": "MK", "MLT": "MT", "MDA": "MD", "NED": "NL", "NIR": "GB", "NOR": "NO", "POL": "PL", "POR": "PT", "IRL": "IE",
    "ROU": "RO", "RUS": "RU", "SMR": "SM", "SVK": "SK", "SVN": "SI", "SWE": "SE", "SUI": "CH", "TUR": "TR",
    "UKR": "UA", "SRB": "RS", "AUS": "AU", "COK": "CK", "FIJ": "FJ", "NZL": "NZ", "PNG": "PG", "SOL": "SB", "TAH": "PF", "TGA": "TO", "VAN": "VU", "SAM": "WS",
    "ARG": "AR", "BOL": "BO", "BRA": "BR", "CHI": "CL", "COL": "CO", "ECU": "EC", "PAR": "PY", "PER": "PE", "URU": "UY", "VEN": "VE", "PLE": "PS",
    "ASA": "AS", "MNG": "MN", "GUM": "GU", "ERI": "ER", "AIA": "AI", "VGB": "VG", "MSR": "MS", "VIR": "VI", "TCA": "TC",
    "NCL": "NC", "BHU": "BT", "DOM": "DO", "GIB": "GI", "BOE": "BQ", "KOS": "XK", "GUF": "GF", "GLP": "GP", "MTQ": "MQ", "SXM": "SX", "SMN": "MF",
    "COM": "KM", "TLS": "TL", "MON": "MC", "SSD": "SS", "NMI": "MP", "TUV": "TV", "MNE": "ME",
}
SPECIAL_FLAGS: dict[str, str] = {
    "ENG": "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f",
    "SCO": "\U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f",
    "WAL": "\U0001f3f4\U000e0067\U000e0062\U000e0077\U000e006c\U000e0073\U000e007f",
}
EU_ISO2: frozenset[str] = frozenset({
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU",
    "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE",
})
EEA_CH_ISO2: frozenset[str] = EU_ISO2 | frozenset({"IS", "LI", "NO", "CH"})


def nation_label(nation_id: int | None) -> str:
    if nation_id is None:
        return ""
    return NATION_CODES.get(int(nation_id), f"#{nation_id}")


def nation_svg_key(nation_id: int | None) -> str:
    if nation_id is None:
        return "XX"
    code = NATION_CODES.get(int(nation_id))
    if not code:
        return "XX"
    special = {"ENG": "GB-ENG", "SCO": "GB-SCT", "WAL": "GB-WLS", "BSQ": "ES-PV", "ZAN": "TZ-ZN"}
    if code in special:
        return special[code]
    iso2 = FIFA_TO_ISO2.get(code, "")
    return iso2 if len(iso2) == 2 else "XX"


def nation_catalog() -> list[dict[str, Any]]:
    by_key: dict[str, set[str]] = {}
    for nid in NATION_CODES:
        k = nation_svg_key(nid)
        code = nation_label(nid)
        if k and k != "XX" and code:
            by_key.setdefault(k, set()).add(code)
    return [{"key": k, "fifa": sorted(v)} for k, v in sorted(by_key.items())]


def nation_flag(nation_id: int | None) -> str:
    if nation_id is None:
        return ""
    code = NATION_CODES.get(int(nation_id))
    if not code:
        return "\U0001f3f3\ufe0f"
    if code in SPECIAL_FLAGS:
        return SPECIAL_FLAGS[code]
    iso2 = FIFA_TO_ISO2.get(code, "")
    if len(iso2) != 2:
        return "\U0001f3f3\ufe0f"
    return chr(0x1F1E6 + ord(iso2[0]) - 65) + chr(0x1F1E6 + ord(iso2[1]) - 65)


EUR_PER_GBP = 1.1641

# Canonical FM27 world currencies: ISO code -> (symbol, display name, rate per 1 GBP).
# Top football currencies are listed first; remaining currencies follow alphabetically.
CURRENCIES: dict[str, tuple[str, str, float]] = {
    "EUR": ("€", "Euro", EUR_PER_GBP),
    "GBP": ("£", "British Pound", 1.0),
    "USD": ("$", "US Dollar", 1.27),
    "TRY": ("₺", "Turkish Lira", 43.5),
    "BRL": ("R$", "Brazilian Real", 7.35),
    "ARS": ("AR$", "Argentine Peso", 1280.0),
    "SAR": ("SAR ", "Saudi Riyal", 4.76),
    "JPY": ("¥", "Japanese Yen", 195.0),
    "KRW": ("₩", "South Korean Won", 1780.0),
    "CNY": ("CN¥", "Chinese Yuan", 9.2),
    "MXN": ("MX$", "Mexican Peso", 25.5),
    "CHF": ("CHF ", "Swiss Franc", 1.12),
    "AUD": ("A$", "Australian Dollar", 1.95),
    "CAD": ("C$", "Canadian Dollar", 1.78),
    "AED": ("AED ", "UAE Dirham", 4.66),
    "QAR": ("QAR ", "Qatari Riyal", 4.62),
    "SEK": ("kr ", "Swedish Krona", 13.7),
    "NOK": ("kr ", "Norwegian Krone", 14.0),
    "DKK": ("kr ", "Danish Krone", 8.68),
    "PLN": ("zł", "Polish Zloty", 5.05),
    "CZK": ("Kč", "Czech Koruna", 29.4),
    "HUF": ("Ft", "Hungarian Forint", 475.0),
    "RON": ("RON ", "Romanian Leu", 5.8),
    "BGN": ("лв", "Bulgarian Lev", 2.28),
    "RSD": ("RSD ", "Serbian Dinar", 136.5),
    "UAH": ("₴", "Ukrainian Hryvnia", 52.5),
    "ISK": ("kr ", "Icelandic Króna", 176.0),
    "ILS": ("₪", "Israeli Shekel", 4.7),
    "ZAR": ("R", "South African Rand", 23.0),
    "EGP": ("E£", "Egyptian Pound", 62.5),
    "NGN": ("₦", "Nigerian Naira", 2050.0),
    "INR": ("₹", "Indian Rupee", 107.0),
    "IDR": ("Rp", "Indonesian Rupiah", 20100.0),
    "THB": ("฿", "Thai Baht", 43.5),
    "MYR": ("RM", "Malaysian Ringgit", 5.65),
    "SGD": ("S$", "Singapore Dollar", 1.7),
    "HKD": ("HK$", "Hong Kong Dollar", 9.88),
    "PHP": ("₱", "Philippine Peso", 74.0),
    "VND": ("₫", "Vietnamese Dong", 32200.0),
    "NZD": ("NZ$", "New Zealand Dollar", 2.15),
    "CLP": ("CL$", "Chilean Peso", 1230.0),
    "COP": ("CO$", "Colombian Peso", 5500.0),
    "PEN": ("S/", "Peruvian Sol", 4.78),
    "UYU": ("$U", "Uruguayan Peso", 53.5),
}


def normalize_currency_code(code: Any, default: str = "EUR") -> str:
    c = str(code or "").strip().upper()
    return c if c in CURRENCIES else default


def currency_symbol(code: str) -> str:
    c = normalize_currency_code(code, "GBP")
    return CURRENCIES[c][0]


def currency_rate(
    code: str,
    eur_rate: float = EUR_PER_GBP,
    custom_rates: dict[str, Any] | None = None,
) -> float:
    c = normalize_currency_code(code, "GBP")
    if isinstance(custom_rates, dict) and c in custom_rates:
        try:
            r = float(custom_rates[c])
            if r > 0:
                return r
        except (TypeError, ValueError):
            pass
    if c == "EUR":
        return float(eur_rate) if eur_rate and eur_rate > 0 else EUR_PER_GBP
    return CURRENCIES[c][2]


def currency_catalog() -> list[dict[str, Any]]:
    return [
        {"code": code, "symbol": sym, "name": name, "rate": rate}
        for code, (sym, name, rate) in CURRENCIES.items()
    ]


def format_money(value: Any, prefix: str = "£") -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        fv = float(value)
        if not math.isfinite(fv):
            return ""
        v = int(fv)
        if v <= 0:
            return f"{prefix}0"
        if v >= 1_000_000_000:
            return f"{prefix}{v / 1_000_000_000:.2f}B"
        if v >= 1_000_000:
            return f"{prefix}{v / 1_000_000:.2f}M"
        if v >= 1_000:
            return f"{prefix}{v / 1_000:.1f}K" if v < 10_000 else f"{prefix}{v / 1_000:.0f}K"
        return f"{prefix}{v}"
    return str(value)


def format_money_in_currency(
    gbp_value: Any,
    currency: str = "GBP",
    eur_rate: float = EUR_PER_GBP,
    custom_rates: dict[str, Any] | None = None,
) -> str:
    if gbp_value is None or isinstance(gbp_value, bool):
        return ""
    if isinstance(gbp_value, (int, float)):
        fv = float(gbp_value)
        if not math.isfinite(fv):
            return ""
        cur = normalize_currency_code(currency, "GBP")
        rate = currency_rate(cur, eur_rate, custom_rates)
        scaled = fv * rate
        if not math.isfinite(scaled):
            return ""
        return format_money(round(scaled), currency_symbol(cur))
    return str(gbp_value)


def build_row(
    player: Any,
    engine: DwrsEngine,
    dev: DevProjection,
    eval_res: dict[str, Any],
    export_extra: dict[str, str] | None,
    target_role: str | None,
    season_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    attrs = engine.player_attr_dict(player)
    best_nat_ip = eval_res["best_natural_ip"]
    best_nat_oop = eval_res["best_natural_oop"]
    best_pure_ip = eval_res["best_pure_ip"]
    best_pure_oop = eval_res["best_pure_oop"]
    all_scores: dict[str, float] = eval_res["all_scores"]

    contract = player.contract
    wage_wk_num = int(contract.wage) if (contract is not None and contract.wage is not None) else 0
    wage_yr_num = wage_wk_num * 52
    contract_end = contract.end.isoformat() if (contract is not None and contract.end is not None) else ""
    squad_status = ""
    if contract is not None and getattr(contract, "squad_status", None) is not None:
        lbl = getattr(contract.squad_status, "label", None)
        if lbl is not None and getattr(lbl, "name", "UNKNOWN") != "UNKNOWN":
            squad_status = lbl.name.replace("_", " ").title()

    pers = player.personality
    raw_attrs = player.attributes
    sec_ids = getattr(player, "second_nation_ids", ()) or ()
    prim_id = getattr(player, "nation_id", None)
    all_nat_ids = ([prim_id] if prim_id is not None else []) + [
        n for n in sec_ids if n is not None and n != prim_id
    ]
    nat_flags = ", ".join(nation_flag(n) for n in all_nat_ids)
    nat_codes = ", ".join(nation_label(n) for n in all_nat_ids)
    nat_keys = [nation_svg_key(n) for n in all_nat_ids]
    h_cm = int(getattr(player, "height_cm", 0) or 0)
    st = season_stats or {}
    val_num = int(player.transfer_value) if isinstance(player.transfer_value, (int, float)) else -1
    rep = getattr(player, "reputation", None)
    club_rep_raw = getattr(player, "club_reputation", None)

    row: dict[str, Any] = {
        "uid": player_export_id(player),
        "save_uid": int(player.uid),
        "name": player.name or "",
        "age": player.age,
        "birth_date": player.birth_date.isoformat() if getattr(player, "birth_date", None) else "",
        "club": player.club_name or "Free Agent",
        "nation": nat_flags,
        "nation_code": nat_codes,
        "nation_keys": nat_keys,
        "height_cm": f"{h_cm} cm" if h_cm > 0 else "",
        "height_num": h_cm,
        "left_foot": int(getattr(player, "left_foot", 0) or 0),
        "right_foot": int(getattr(player, "right_foot", 0) or 0),
        "positions": ", ".join(eval_res["positions"]),
        "is_gk": bool(eval_res.get("is_gk", False)),
        "caps": int(st.get("caps", 0)),
        "apps": int(st.get("apps", 0)),
        "goals": int(st.get("goals", 0)),
        "assists": int(st.get("assists", 0)),
        "avg_rating": round(float(st["avg_rating"]), 2) if st.get("avg_rating") is not None else None,
        "ca": dev.ca,
        "pa": dev.pa if dev.pa is not None else "",
        "gap": dev.headroom,
        "dev_pct": dev.dev_probability,
        "ga_dev_pct": dev.ga_dev_probability,
        "proj_ca": dev.projected_ca,
        "prof": dev.professionalism,
        "amb": dev.ambition,
        "det": dev.determination,
        "work_rate": dev.work_rate,
        "nat_fit": dev.natural_fitness,
        "pres": dev.pressure,
        "cons": dev.consistency,
        "imp_m": dev.important_matches,
        "inj": dev.injury_proneness,
        "loyalty": int(pers.loyalty) if pers is not None else 10,
        "adaptability": int(pers.adaptability) if pers is not None else 10,
        "sportsmanship": int(pers.sportsmanship) if pers is not None else 10,
        "temperament": int(pers.temperament) if pers is not None else 10,
        "controversy": int(pers.controversy) if pers is not None else 10,
        "versatility": int(raw_attrs.versatility) if raw_attrs is not None else 10,
        "dirtiness": int(raw_attrs.dirtiness) if raw_attrs is not None else 10,
        "rep_current": int(rep.current) if getattr(rep, "current", None) is not None else None,
        "rep_home": int(rep.home) if getattr(rep, "home", None) is not None else None,
        "rep_world": int(rep.world) if getattr(rep, "world", None) is not None else None,
        "rep_bucket": int(rep.bucket) if getattr(rep, "bucket", None) is not None else None,
        "club_reputation": int(club_rep_raw) if club_rep_raw is not None else None,
        "pace": attrs["Pace"],
        "acc": attrs["Acceleration"],
        "sta": attrs["Stamina"],
        "jmp": attrs["Jumping Reach"],
        "best_ip_role": best_nat_ip[0] if best_nat_ip else "",
        "best_ip_score": round(best_nat_ip[1], 1) if best_nat_ip else 0.0,
        "best_oop_role": best_nat_oop[0] if best_nat_oop else "",
        "best_oop_score": round(best_nat_oop[1], 1) if best_nat_oop else 0.0,
        "pure_ip_role": best_pure_ip[0] if best_pure_ip else "",
        "pure_ip_score": round(best_pure_ip[1], 1) if best_pure_ip else 0.0,
        "pure_oop_role": best_pure_oop[0] if best_pure_oop else "",
        "pure_oop_score": round(best_pure_oop[1], 1) if best_pure_oop else 0.0,
        "target_role": target_role or "",
        "target_score": round(all_scores.get(target_role, 0.0), 1) if target_role else None,
        "value": format_money(player.transfer_value) if val_num >= 0 else "",
        "value_num": val_num,
        "wage": format_money(wage_yr_num) if wage_wk_num > 0 else "",
        "wage_yr": format_money(wage_yr_num) if wage_wk_num > 0 else "",
        "wage_yr_num": wage_yr_num,
        "wage_wk": format_money(wage_wk_num) if wage_wk_num > 0 else "",
        "wage_wk_num": wage_wk_num,
        "contract_end": contract_end,
        "squad_status": squad_status,
        "on_loan": "Yes" if getattr(player, "on_loan", False) else "",
        "all_scores": all_scores,
        "attrs": attrs,
        "extra": export_extra or {},
    }
    return row


def write_csv(
    rows: list[dict[str, Any]],
    out_csv: Path,
    include_all_roles: bool,
    engine: DwrsEngine,
    currency: str = "EUR",
    eur_rate: float = EUR_PER_GBP,
    extra_role_cols: list[str] | None = None,
) -> None:
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    cur = normalize_currency_code(currency, "EUR")
    sym = currency_symbol(cur).strip()
    base_cols = [
        "uid", "name", "age", "nation_code", "club", "positions", "height_cm",
        "caps", "apps", "ca", "pa", "gap", "dev_pct", "ga_dev_pct", "proj_ca",
        "best_ip_role", "best_ip_score", "best_oop_role", "best_oop_score",
        "pure_ip_role", "pure_ip_score", "pure_oop_role", "pure_oop_score",
        "prof", "amb", "det", "work_rate", "pres", "cons", "imp_m", "inj",
        "pace", "acc", "sta", "jmp", "value", "wage_yr", "contract_end",
    ]
    if rows and rows[0].get("target_role"):
        base_cols.insert(10, "target_role")
        base_cols.insert(11, "target_score")
    header_rename = {"value": f"Value {sym}", "wage_yr": f"Wage {sym}/yr"}
    extra_cols = sorted({k for r in rows for k in (r.get("extra") or {}).keys() if k.lower() not in ("uid", "unique id", "name")})
    if include_all_roles:
        role_cols = list(engine.valid_roles)
    else:
        role_cols = [r for r in (extra_role_cols or ()) if r in engine.plans]

    def _role_hdr(rid: str) -> str:
        if rid.endswith(("-IP", "-OOP")):
            return rid
        ph = engine.role_phases.get(rid, "").upper()
        return f"{rid} ({ph})" if ph else rid

    headers = [header_rename.get(c, c) for c in base_cols] + extra_cols + [_role_hdr(r) for r in role_cols]

    def _csv_val(r: dict[str, Any], col: str) -> Any:
        if col == "value":
            vnum = r.get("value_num", -1)
            return format_money_in_currency(vnum, cur, eur_rate) if isinstance(vnum, (int, float)) and vnum >= 0 else ""
        if col == "wage_yr":
            wnum = r.get("wage_yr_num", 0)
            return format_money_in_currency(wnum, cur, eur_rate) if isinstance(wnum, (int, float)) and wnum > 0 else ""
        if col == "proj_ca":
            return int(r["proj_ca"]) if r.get("proj_ca") is not None else ""
        return r.get(col, "")

    with open(out_csv, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for r in rows:
            line = [_csv_val(r, c) for c in base_cols]
            extra_map = r.get("extra") or {}
            line.extend(extra_map.get(c, "") for c in extra_cols)
            if role_cols:
                scores = (r.get("all_scores") or r.get("role_scores") or {}) if include_all_roles else (r.get("role_scores") or r.get("all_scores") or {})
                line.extend(scores.get(role, "") for role in role_cols)
            writer.writerow(line)


def write_html(rows: list[dict[str, Any]], out_html: Path, meta: dict[str, Any], engine: DwrsEngine) -> None:
    out_html.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": meta,
        "role_phases": engine.role_phases,
        "role_display": engine.role_display,
        "pos_roles": engine.position_to_roles,
        "rows": rows,
    }
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>FM27 Analyzer — {html.escape(str(meta.get('save_name', '')))}</title>
<style>
  :root {{ --bg:#0f1216; --panel:#171c22; --line:#262e38; --text:#e6edf3; --muted:#8b949e; --accent:#4ea1ff; --good:#3fb950; --warn:#d29922; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--text); }}
  header {{ padding:14px 20px; border-bottom:1px solid var(--line); background:var(--panel); display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; }}
  h1 {{ margin:0; font-size:15px; font-weight:600; }}
  .meta {{ color:var(--muted); font-size:12px; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:8px; padding:12px 20px; border-bottom:1px solid var(--line); background:#13171d; align-items:center; }}
  input, select {{ background:#0d1117; color:var(--text); border:1px solid var(--line); border-radius:6px; padding:6px 9px; font-size:12px; }}
  input[type=number] {{ width:78px; }}
  .wrap {{ overflow:auto; max-height:calc(100vh - 135px); }}
  table {{ width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; }}
  th, td {{ padding:6px 8px; border-bottom:1px solid var(--line); text-align:left; white-space:nowrap; }}
  th {{ position:sticky; top:0; background:var(--panel); cursor:pointer; user-select:none; font-size:11px; text-transform:uppercase; color:var(--muted); z-index:2; }}
  th:hover {{ color:var(--text); }}
  tr.row:hover {{ background:#1d242d; cursor:pointer; }}
  .num {{ text-align:right; }}
  .hi {{ color:var(--good); font-weight:600; }}
  .mid {{ color:var(--warn); }}
  .tag {{ display:inline-block; padding:1px 6px; border-radius:4px; background:#212832; font-size:11px; }}
  #drawer {{ position:fixed; right:0; top:0; width:min(540px, 95vw); height:100vh; background:var(--panel); border-left:1px solid var(--line); box-shadow:-8px 0 30px rgba(0,0,0,.5); z-index:10; display:none; flex-direction:column; }}
  #drawer.open {{ display:flex; }}
  #drawer-head {{ padding:14px 16px; border-bottom:1px solid var(--line); display:flex; justify-content:space-between; align-items:center; }}
  #drawer-body {{ padding:14px 16px; overflow:auto; flex:1; }}
  .grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-top:10px; }}
  .card {{ background:#11151a; border:1px solid var(--line); border-radius:8px; padding:10px; }}
  .card h3 {{ margin:0 0 8px 0; font-size:12px; color:var(--muted); text-transform:uppercase; }}
  .rline {{ display:flex; justify-content:space-between; padding:2px 0; border-bottom:1px dashed #1f252e; font-size:12px; }}
  .nat {{ color:var(--accent); font-weight:600; }}
  button {{ background:#212832; color:var(--text); border:1px solid var(--line); border-radius:6px; padding:5px 10px; cursor:pointer; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>Self-Contained FM27 Analyzer</h1>
    <div class="meta" id="meta-line"></div>
  </div>
  <div class="meta" id="count-line"></div>
</header>
<div class="controls">
  <input id="q" type="text" placeholder="Search name, club, UID, position..." style="min-width:220px">
  <input id="minAge" type="number" placeholder="Min Age">
  <input id="maxAge" type="number" placeholder="Max Age">
  <input id="minPa" type="number" placeholder="Min PA">
  <input id="minDev" type="number" placeholder="Min Dev%">
  <select id="roleCol"></select>
</div>
<div class="wrap">
  <table id="tbl">
    <thead><tr id="thead"></tr></thead>
    <tbody id="tbody"></tbody>
  </table>
</div>
<aside id="drawer">
  <div id="drawer-head">
    <strong id="d-title"></strong>
    <button onclick="document.getElementById('drawer').classList.remove('open')">Close</button>
  </div>
  <div id="drawer-body"></div>
</aside>
<script>
const DATA = {data_json};
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}}[c]));
const meta = DATA.meta;
document.getElementById("meta-line").textContent =
  `Save: ${{meta.save_name}} (Build ${{meta.build}}, ${{meta.game_date}}) | Hidden HG: ${{meta.include_hidden_hg ? "ON" : "OFF"}} | RoleShare: ${{(meta.role_share*100).toFixed(0)}}%` +
  (meta.export_file ? ` | Filtered by export: ${{meta.export_file}} (${{meta.export_uids}} UIDs)` : "");

const roleSel = document.getElementById("roleCol");
const roles = Object.keys(DATA.role_phases).sort();
roleSel.innerHTML = `<option value="">-- Optional Role Column --</option>` +
  roles.map(r => `<option value="${{esc(r)}}" ${{meta.target_role === r ? "selected" : ""}}>${{esc(r)}} (${{esc(DATA.role_phases[r].toUpperCase())}}) - ${{esc(DATA.role_display[r] || r)}}</option>`).join("");

let sortKey = meta.target_role ? "_selRole" : "proj_ca";
let sortDir = -1;

const cols = [
  ["name", "Player", "text"],
  ["age", "Age", "num"],
  ["club", "Club", "text"],
  ["positions", "Pos", "text"],
  ["ca", "CA", "num"],
  ["pa", "PA", "num"],
  ["gap", "Gap", "num"],
  ["dev_pct", "Dev%", "num"],
  ["proj_ca", "Proj", "num"],
  ["best_ip_score", "Best IP", "num"],
  ["best_oop_score", "Best OOP", "num"],
  ["pure_ip_score", "Pure IP", "num"],
  ["_selRole", "Selected Role", "num"],
  ["prof", "Prof", "num"],
  ["amb", "Amb", "num"],
  ["pres", "Pres", "num"],
  ["cons", "Cons", "num"],
  ["imp_m", "ImpM", "num"],
  ["inj", "Inj", "num"],
  ["pace", "Pac", "num"],
  ["acc", "Acc", "num"],
  ["sta", "Sta", "num"],
  ["jmp", "Jmp", "num"],
  ["value", "Value", "text"]
];

function renderHead() {{
  const tr = document.getElementById("thead");
  tr.innerHTML = cols.map(([k, label, cls]) =>
    `<th class="${{cls}}" data-k="${{k}}">${{k === "_selRole" && roleSel.value ? roleSel.value : label}}${{sortKey === k ? (sortDir < 0 ? " ▼" : " ▲") : ""}}</th>`
  ).join("");
  tr.querySelectorAll("th").forEach(th => th.onclick = () => {{
    const k = th.dataset.k;
    if (sortKey === k) sortDir *= -1; else {{ sortKey = k; sortDir = -1; }}
    render();
  }});
}}

function valOf(r, k) {{
  if (k === "_selRole") {{
    const sel = roleSel.value;
    return sel ? (r.all_scores[sel] ?? null) : null;
  }}
  return r[k] ?? null;
}}

const fmt1 = v => (typeof v === "number" && Number.isFinite(v)) ? v.toFixed(1) : "-";

function render() {{
  renderHead();
  const q = document.getElementById("q").value.trim().toLowerCase();
  const minAge = document.getElementById("minAge").valueAsNumber;
  const maxAge = document.getElementById("maxAge").valueAsNumber;
  const minPa = Number(document.getElementById("minPa").value || 0);
  const minDev = document.getElementById("minDev").valueAsNumber;

  const filtered = DATA.rows.filter(r => {{
    if (Number.isFinite(minAge) && (r.age == null || r.age < minAge)) return false;
    if (Number.isFinite(maxAge) && (r.age == null || r.age > maxAge)) return false;
    if ((Number(r.pa) || 0) < minPa) return false;
    if (Number.isFinite(minDev) && (r.dev_pct == null || r.dev_pct < minDev)) return false;
    if (q) {{
      const hay = `${{r.uid}} ${{r.name}} ${{r.club}} ${{r.positions}} ${{r.best_ip_role}} ${{r.best_oop_role}}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  filtered.sort((a, b) => {{
    const va = valOf(a, sortKey), vb = valOf(b, sortKey);
    const na = va == null || va === "";
    const nb = vb == null || vb === "";
    if (na && nb) return 0;
    if (na) return 1;
    if (nb) return -1;
    if (typeof va === "number" || typeof vb === "number") return (Number(va) - Number(vb)) * sortDir;
    return String(va).localeCompare(String(vb)) * sortDir;
  }});

  document.getElementById("count-line").textContent = `Showing ${{filtered.length}} of ${{DATA.rows.length}} players`;
  const sel = roleSel.value;
  const tbody = document.getElementById("tbody");
  tbody.innerHTML = filtered.slice(0, 500).map((r, i) => {{
    const selScore = sel ? fmt1(r.all_scores[sel]) : "-";
    return `<tr class="row" data-uid="${{r.uid}}">
      <td><strong>${{esc(r.name)}}</strong> <span class="meta">#${{r.uid}}</span></td>
      <td class="num">${{r.age ?? ""}}</td>
      <td>${{esc(r.club)}}</td>
      <td><span class="tag">${{esc(r.positions || "-")}}</span></td>
      <td class="num">${{r.ca}}</td>
      <td class="num">${{r.pa}}</td>
      <td class="num">${{r.gap}}</td>
      <td class="num ${{r.dev_pct >= 65 ? "hi" : (r.dev_pct >= 35 ? "mid" : "")}}">${{r.dev_pct == null ? "" : fmt1(r.dev_pct) + "%"}}</td>
      <td class="num"><strong>${{r.proj_ca == null ? "" : Math.trunc(r.proj_ca)}}</strong></td>
      <td class="num"><span class="meta">${{esc(r.best_ip_role)}}</span> <strong>${{fmt1(r.best_ip_score)}}</strong></td>
      <td class="num"><span class="meta">${{esc(r.best_oop_role)}}</span> <strong>${{fmt1(r.best_oop_score)}}</strong></td>
      <td class="num"><span class="meta">${{esc(r.pure_ip_role)}}</span> ${{fmt1(r.pure_ip_score)}}</td>
      <td class="num"><strong>${{selScore}}</strong></td>
      <td class="num">${{r.prof}}</td>
      <td class="num">${{r.amb}}</td>
      <td class="num">${{r.pres}}</td>
      <td class="num">${{r.cons}}</td>
      <td class="num">${{r.imp_m}}</td>
      <td class="num">${{r.inj}}</td>
      <td class="num">${{r.pace}}</td>
      <td class="num">${{r.acc}}</td>
      <td class="num">${{r.sta}}</td>
      <td class="num">${{r.jmp}}</td>
      <td>${{esc(r.value)}}</td>
    </tr>`;
  }}).join("");

  tbody.querySelectorAll("tr.row").forEach(tr => tr.onclick = () => openDrawer(Number(tr.dataset.uid)));
}}

function openDrawer(uid) {{
  const r = DATA.rows.find(x => x.uid === uid);
  if (!r) return;
  document.getElementById("d-title").textContent = `${{r.name}} (${{r.age ?? "Age unknown"}}, ${{r.club}}) — UID ${{r.uid}}`;
  const natSet = new Set();
  (r.positions ? r.positions.split(", ") : []).forEach(p => (DATA.pos_roles[p] || []).forEach(role => natSet.add(role)));

  const ipRoles = Object.entries(r.all_scores).filter(([k]) => DATA.role_phases[k] === "ip").sort((a,b) => b[1] - a[1]);
  const oopRoles = Object.entries(r.all_scores).filter(([k]) => DATA.role_phases[k] === "oop").sort((a,b) => b[1] - a[1]);

  const roleHtml = list => list.map(([role, score]) =>
    `<div class="rline"><span class="${{natSet.has(role) ? "nat" : ""}}">${{esc(role)}} · ${{esc(DATA.role_display[role] || role)}}</span><strong>${{fmt1(score)}}</strong></div>`
  ).join("");

  const extraHtml = Object.keys(r.extra).length
    ? `<div class="card" style="margin-top:10px"><h3>In-Game Export Fields</h3>` +
      Object.entries(r.extra).map(([k, v]) => `<div class="rline"><span>${{esc(k)}}</span><span>${{esc(v)}}</span></div>`).join("") +
      `</div>` : "";

  document.getElementById("drawer-body").innerHTML = `
    <div class="card">
      <h3>Development & Hidden Profile</h3>
      <div class="rline"><span>CA / PA / Gap</span><strong>${{r.ca}} / ${{r.pa}} (+${{r.gap}})</strong></div>
      <div class="rline"><span>Dev Probability / Projected CA</span><strong>${{r.dev_pct == null ? "Age unknown" : fmt1(r.dev_pct) + "%" + (r.proj_ca == null ? "" : " → " + Math.trunc(r.proj_ca))}}</strong></div>
      <div class="rline"><span>Prof / Amb / Det / InjProneness</span><strong>${{r.prof}} / ${{r.amb}} / ${{r.det}} / ${{r.inj}}</strong></div>
      <div class="rline"><span>Pressure / Consistency / Imp.Matches</span><strong>${{r.pres}} / ${{r.cons}} / ${{r.imp_m}}</strong></div>
      <div class="rline"><span>Contract / Value / Wage</span><strong>${{r.contract_end || "-"}} / ${{r.value || "-"}} / ${{r.wage || "-"}}</strong></div>
    </div>
    ${{extraHtml}}
    <div class="grid2">
      <div class="card"><h3>In Possession (40) · blue = natural</h3>${{roleHtml(ipRoles)}}</div>
      <div class="card"><h3>Out of Possession (39) · blue = natural</h3>${{roleHtml(oopRoles)}}</div>
    </div>`;
  document.getElementById("drawer").classList.add("open");
}}

["q", "minAge", "maxAge", "minPa", "minDev", "roleCol"].forEach(id =>
  document.getElementById(id).addEventListener("input", render)
);
render();
</script>
</body>
</html>"""
    out_html.write_text(doc, encoding="utf-8")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Self-contained bloat-free FM27 analyzer.")
    parser.add_argument("--save", help="Path to .fm save file (defaults to newest in FM27 games folder).")
    parser.add_argument("--export", help="Optional CSV/HTML export from FM27 Exporter or FM-View-Exporter.")
    parser.add_argument("--latest-export", action="store_true", help="Auto-load newest export from FM27 exports folder.")
    parser.add_argument("--my-club", action="store_true", help="Filter to your currently managed club.")
    parser.add_argument("--club", help="Filter by club name substring.")
    parser.add_argument("--pos", help="Filter by position (e.g. GK, DC, ST, AM (R)).")
    parser.add_argument("--role", help="Score & sort by a specific FM27 role abbreviation (e.g. DLF, BCB, BGK).")
    parser.add_argument("--pure", action="store_true", help="Sort by Pure Best IP score ignoring position familiarity.")
    parser.add_argument("--min-age", type=int)
    parser.add_argument("--max-age", type=int)
    parser.add_argument("--min-ca", type=int, default=0)
    parser.add_argument("--min-pa", type=int, default=0)
    parser.add_argument("--min-gap", type=int, default=0, help="Minimum (PA - CA) headroom.")
    parser.add_argument("--min-dev", type=float, default=0.0, help="Minimum development probability (0-100).")
    parser.add_argument("--sort", choices=("proj_ca", "dev_pct", "pa", "ca", "gap", "best_ip", "best_oop", "pure_ip", "role"), default=None)
    parser.add_argument("--limit", type=int, default=200, help="Max rows in report/CSV (0 = all matched).")
    parser.add_argument("--top", type=int, default=25, help="Rows printed in terminal table.")
    parser.add_argument("--no-hidden-hg", action="store_true", help="Disable hidden empirical/HG match stats (Pressure, Consistency, ImpMatches, etc.).")
    parser.add_argument("--rating-mode", choices=("strict", "empirical", "legacy"), default=None, help="Role rating calculation engine (default from config: strict).")
    parser.add_argument("--dev-mode", choices=("empirical", "legacy"), default=None, help="Development probability model (default from config: empirical).")
    parser.add_argument("--all-roles-csv", action="store_true", help="Include all 79 role columns in players.csv.")
    parser.add_argument("--out-dir", default=str(ROOT / "out"), help="Output directory for report.html and players.csv.")
    args = parser.parse_args()

    t0 = time.perf_counter()
    cfg = load_config(ROOT / "config.json")
    dwrs_cfg = dict(cfg["dwrs"])
    dev_cfg = dict(cfg["development"])
    if args.rating_mode:
        dwrs_cfg["rating_mode"] = args.rating_mode
    if args.dev_mode:
        dev_cfg["dev_mode"] = args.dev_mode

    engine = DwrsEngine(
        ROOT / "data" / "definitions_fm27.json",
        ROOT / "data" / "harvestgreen-comparison.json",
        rating_mode=str(dwrs_cfg.get("rating_mode", "strict")),
        role_share=float(dwrs_cfg.get("role_share", 0.33)),
        gk_role_share=float(dwrs_cfg.get("gk_role_share", 0.20)),
        key_factor=float(dwrs_cfg.get("key_factor", 1.5)),
        preferable_factor=float(dwrs_cfg.get("preferable_factor", 1.2)),
        cutoff_pp=float(dwrs_cfg.get("cutoff_pp", 4.0)),
        include_hidden_hg=(not args.no_hidden_hg) and bool(dwrs_cfg.get("include_hidden_hg", True)),
        custom_weights=dwrs_cfg.get("custom_weights"),
        custom_curves=dwrs_cfg.get("custom_curves"),
        custom_role_mods=dwrs_cfg.get("custom_role_mods"),
        custom_role_weights=dwrs_cfg.get("custom_role_weights"),
        pos_familiarity_boost=float(dwrs_cfg.get("pos_familiarity_boost", 0.0)),
        pos_familiarity_scope=str(dwrs_cfg.get("pos_familiarity_scope", "both")),
        custom_role_familiarity=dwrs_cfg.get("custom_role_familiarity"),
        custom_synergies=dwrs_cfg.get("custom_synergies"),
    )

    if args.role and args.role not in engine.plans:
        print(f"Unknown role '{args.role}'. Valid FM27 roles ({len(engine.valid_roles)}): {', '.join(engine.valid_roles)}", file=sys.stderr)
        return 2

    export_data: ExportedFilter | None = None
    if args.export:
        export_data = load_export(Path(args.export).expanduser())
    elif args.latest_export:
        exp_dir = resolve_exports_dir(cfg)
        latest = find_latest_export(exp_dir)
        if latest is None:
            print(f"No export files found in {exp_dir}", file=sys.stderr)
            return 2
        export_data = load_export(latest)

    save_path = resolve_save_path(args.save, cfg)
    min_pos_rating = int(dwrs_cfg.get("min_position_rating", 15))
    club_needle = args.club.strip().lower() if args.club else ""

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with save_snapshot(save_path) as snapshot, fmsave.open(snapshot) as save:
            info = save.info
            managed = save.managed_clubs()
            managed_uid = managed[0].club_uid if managed else None
            players = save.players()

    candidates: list[tuple[Any, DevProjection]] = []
    for p in players:
        if export_data is not None and player_export_id(p) not in export_data.uids:
            continue
        if args.my_club and (
            managed_uid is None
            or (p.club_uid != managed_uid and getattr(p, "loan_parent_club_uid", None) != managed_uid)
        ):
            continue
        if club_needle and club_needle not in (p.club_name or "").lower():
            continue
        if args.min_age is not None and (p.age is None or p.age < args.min_age):
            continue
        if args.max_age is not None and (p.age is None or p.age > args.max_age):
            continue
        if p.ability.current < args.min_ca:
            continue
        if args.min_pa > 0 and (p.ability.potential is None or p.ability.potential < args.min_pa):
            continue
        if args.pos and not matches_pos_filter(engine.player_positions(p, min_pos_rating), args.pos):
            continue
        dev = compute_development(p, dev_cfg)
        if dev.headroom < args.min_gap:
            continue
        if args.min_dev > 0 and (dev.dev_probability is None or dev.dev_probability < args.min_dev):
            continue
        candidates.append((p, dev))

    sort_mode = args.sort or ("role" if args.role else ("pure_ip" if args.pure else "proj_ca"))
    # Pre-prune huge un-filtered scans before evaluating all 79 roles.
    if sort_mode in ("proj_ca", "dev_pct", "pa", "ca", "gap"):
        key_fn = {
            "proj_ca": lambda x: x[1].projected_ca,
            "dev_pct": lambda x: x[1].dev_probability,
            "pa": lambda x: x[1].pa or 0,
            "ca": lambda x: x[1].ca,
            "gap": lambda x: x[1].headroom,
        }[sort_mode]
        candidates.sort(key=lambda item: (key_fn(item) is not None, key_fn(item)), reverse=True)
        if args.limit > 0:
            candidates = candidates[: args.limit]
    elif sort_mode == "role" and args.role and len(candidates) > 500:
        scored_fast = [
            (engine.evaluate_dict(engine.player_attr_dict(p), args.role, engine.player_pos_tuple(p)) or 0.0, p, dev)
            for p, dev in candidates
        ]
        scored_fast.sort(key=lambda x: x[0], reverse=True)
        if args.limit > 0:
            scored_fast = scored_fast[: args.limit]
        candidates = [(p, dev) for _, p, dev in scored_fast]

    rows: list[dict[str, Any]] = []
    for p, dev in candidates:
        eval_res = engine.evaluate_player(p, min_pos_rating)
        extra = export_data.rows_by_uid.get(player_export_id(p)) if export_data is not None else None
        rows.append(build_row(p, engine, dev, eval_res, extra, args.role))

    final_sort_key = {
        "proj_ca": lambda r: r["proj_ca"],
        "dev_pct": lambda r: r["dev_pct"],
        "pa": lambda r: r["pa"] if isinstance(r["pa"], int) else 0,
        "ca": lambda r: r["ca"],
        "gap": lambda r: r["gap"],
        "best_ip": lambda r: r["best_ip_score"],
        "best_oop": lambda r: r["best_oop_score"],
        "pure_ip": lambda r: r["pure_ip_score"],
        "role": lambda r: r["target_score"] or 0.0,
    }[sort_mode]
    rows.sort(key=lambda row: (final_sort_key(row) is not None, final_sort_key(row)), reverse=True)
    if args.limit > 0:
        rows = rows[: args.limit]

    out_dir = Path(args.out_dir)
    out_csv = out_dir / "players.csv"
    out_html = out_dir / "report.html"
    write_csv(
        rows,
        out_csv,
        args.all_roles_csv,
        engine,
        str(cfg.get("currency", "EUR")),
        float(cfg.get("eur_per_gbp", EUR_PER_GBP)),
    )
    write_html(
        rows,
        out_html,
        {
            "save_name": save_path.name,
            "build": info.build,
            "game_date": str(info.game_date),
            "include_hidden_hg": engine.include_hidden_hg,
            "role_share": engine.role_share,
            "target_role": args.role or "",
            "export_file": export_data.source_path.name if export_data else "",
            "export_uids": len(export_data.uids) if export_data else 0,
        },
        engine,
    )

    elapsed = time.perf_counter() - t0
    print(f"Save: {save_path.name} ({info.game} {info.build}, {info.game_date}) | Matched: {len(rows)} | {elapsed:.2f}s")
    if export_data:
        print(f"Export filter: {export_data.source_path.name} ({len(export_data.uids)} UIDs)")
    print(f"CSV:  {out_csv}")
    print(f"HTML: {out_html}\n")

    hdr = f"{'Name':24} {'Age':>3} {'Club':22} {'Pos':10} {'CA':>3} {'PA':>3} {'Gap':>3} {'Dev%':>5} {'Proj':>5} {'Prf':>3} {'Amb':>3} {'Prs':>3} {'Best IP':13} {'Best OOP':13} {'Pure IP':13}"
    if args.role:
        hdr += f" {args.role:>8}"
    print(hdr)
    print("-" * len(hdr))
    for r in rows[: args.top]:
        b_ip = f"{r['best_ip_role']} {r['best_ip_score']:.1f}".strip()
        b_oop = f"{r['best_oop_role']} {r['best_oop_score']:.1f}".strip()
        p_ip = f"{r['pure_ip_role']} {r['pure_ip_score']:.1f}".strip()
        age = "" if r["age"] is None else str(r["age"])
        dev_pct = "" if r["dev_pct"] is None else f"{r['dev_pct']:.1f}%"
        proj_ca = "" if r["proj_ca"] is None else str(int(r["proj_ca"]))
        line = (
            f"{r['name'][:24]:24} {age:>3} {r['club'][:22]:22} {r['positions'][:10]:10} "
            f"{r['ca']:>3} {str(r['pa']):>3} {r['gap']:>3} {dev_pct:>5} {proj_ca:>5} "
            f"{r['prof']:>3} {r['amb']:>3} {r['pres']:>3} {b_ip[:13]:13} {b_oop[:13]:13} {p_ip[:13]:13}"
        )
        if args.role:
            line += f" {r['target_score'] or 0.0:>8.1f}"
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
