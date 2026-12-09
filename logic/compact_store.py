# language: Python 3.11+, file: logic/compact_store.py, target: Strictly Rust-backed (FMCS08) zero-pymalloc C-ABI bridge to native fm_compact_store engine
from __future__ import annotations

from array import array
import base64
from contextlib import closing
import ctypes
import datetime as dt
from functools import lru_cache
import json
import math
import os
import sqlite3
import struct
import sys
import tempfile
import threading
import unicodedata
import zlib
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import analyze as core_analyze
from dev import compute_development_from_inputs, is_gk_pos_tuple
from dwrs import (
    ATTR_INDEX,
    ATTR_VEC_LEN,
    DwrsEngine,
    decode_pos_mask,
)
from parallel_eval import CancelToken, ParallelEvaluator, PlayerSlab
import save_importer as _si

LOGIC_DIR = Path(__file__).resolve().parent
NATIVE_DIRS: tuple[Path, ...] = (LOGIC_DIR / "data" / "native", LOGIC_DIR / "native")
_EXPECTED_STORE_ABI = 2
_WIRE_MAGIC = b"FMCS09"

_INT64_NONE = -(1 << 62)
_INT32_NONE = -2147483648
_INT16_NONE = -32768
_INT8_NONE = -128
_SCORE_NONE = -32768
_DEV_NONE = -32768
_DATE_EPOCH_ORD = dt.date(1900, 1, 1).toordinal()

_FLAG_IS_FREE = 1 << 0
_FLAG_GENDER_SHIFT = 1
_FLAG_ON_LOAN = 1 << 3
_FLAG_PERS_KNOWN = 1 << 4
_FLAG_SKILLS_NONE = 1 << 5
_FLAG_RC_NONE = 1 << 6
_FLAG_AVGR_NONE = 1 << 7

_IDX_PACE = ATTR_INDEX["Pace"]
_IDX_ACC = ATTR_INDEX["Acceleration"]
_IDX_STA = ATTR_INDEX["Stamina"]
_IDX_JMP = ATTR_INDEX["Jumping Reach"]

_PERS_COLS: tuple[str, ...] = (
    "prof", "amb", "pres", "det", "work_rate", "nat_fit", "inj", "cons", "imp_m",
    "loyalty", "adaptability", "sportsmanship", "temperament", "controversy",
    "versatility", "dirtiness",
)
_PERS_INDEX: dict[str, int] = {name: i for i, name in enumerate(_PERS_COLS)}
_INSERT_COLS_TUPLE = _si._COLS
_COL_POS = {name: i for i, name in enumerate(_INSERT_COLS_TUPLE)}

_PACK_DEV_14H = struct.Struct("<14h").pack
_UNPACK_DEV_14H = struct.Struct("<14h").unpack
_ROW_HDR_STRUCT = struct.Struct("<I7q4i8H11h4B54s14s16B")
_ROW_HDR_SIZE = _ROW_HDR_STRUCT.size  # 202 bytes

_GROUP_ID: dict[str, int] = {
    "development": 0,
    "best_ip": 1,
    "best_oop": 2,
    "pure_ip": 3,
    "pure_oop": 4,
}
_GROUP_SUM_OFF: dict[str, int] = {
    "best_ip": 0,
    "best_oop": 2,
    "pure_ip": 4,
    "pure_oop": 6,
}

# Column codes matching Rust FmStore::dec_col_i64_and_none
_COL_CODE: dict[str, tuple[int, int, float]] = {
    "uid": (1, 0, 1.0),
    "age": (2, 0, 1.0),
    "ca": (3, 0, 1.0),
    "pa": (4, 0, 1.0),
    "gap": (5, 0, 1.0),
    "value": (6, 0, 1.0),
    "value_num": (6, 0, 1.0),
    "wage_wk": (7, 0, 1.0),
    "wage_wk_num": (7, 0, 1.0),
    "wage_yr": (7, 0, 52.0),
    "wage_yr_num": (7, 0, 52.0),
    "wage_mo": (7, 0, 52.0 / 12.0),
    "release_clause": (8, 0, 1.0),
    "release_clause_num": (8, 0, 1.0),
    "birth_date": (9, 0, 1.0),
    "contract_end": (10, 0, 1.0),
    "height_cm": (11, 0, 1.0),
    "height_num": (11, 0, 1.0),
    "left_foot": (12, 0, 1.0),
    "right_foot": (13, 0, 1.0),
    "caps": (14, 0, 1.0),
    "apps": (15, 0, 1.0),
    "goals": (16, 0, 1.0),
    "assists": (17, 0, 1.0),
    "avg_rating": (18, 0, 0.01),
    "rep_current": (19, 0, 1.0),
    "rep_home": (20, 0, 1.0),
    "rep_world": (21, 0, 1.0),
    "rep_bucket": (22, 0, 1.0),
    "club_reputation": (23, 0, 1.0),
    "dev_pct": (24, 0, 0.01),
    "ga_dev_pct": (25, 0, 0.01),
    "proj_ca": (26, 0, 0.01),
    "best_ip": (27, 0, 0.1),
    "best_ip_score": (27, 0, 0.1),
    "best_oop": (28, 0, 0.1),
    "best_oop_score": (28, 0, 0.1),
    "pure_ip": (29, 0, 0.1),
    "pure_ip_score": (29, 0, 0.1),
    "pure_oop": (30, 0, 0.1),
    "pure_oop_score": (30, 0, 0.1),
    "pace": (31, _IDX_PACE, 1.0),
    "acc": (31, _IDX_ACC, 1.0),
    "sta": (31, _IDX_STA, 1.0),
    "jmp": (31, _IDX_JMP, 1.0),
    "skill_count": (33, 0, 1.0),
}


def _resolve_col_code(key: str) -> tuple[int, int, float] | None:
    hit = _COL_CODE.get(key)
    if hit is not None:
        return hit
    if key.startswith("attr:"):
        aidx = ATTR_INDEX.get(key[5:])
        if aidx is not None:
            return (31, aidx, 1.0)
    pidx = _PERS_INDEX.get(key)
    if pidx is not None:
        return (32, pidx, 1.0)
    return None


def _native_store_candidates() -> tuple[Path, ...]:
    if os.name == "nt":
        names = ("fm_compact_store.dll",)
    elif sys.platform == "darwin":
        names = ("libfm_compact_store.dylib", "fm_compact_store.dylib")
    else:
        names = ("libfm_compact_store.so", "fm_compact_store.so")
    return tuple(ndir / nm for ndir in NATIVE_DIRS for nm in names)


def _load_rust_store_lib() -> Any:
    last_err: Exception | None = None
    for cand in _native_store_candidates():
        if not cand.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(cand))
            lib.fm_cs_version.argtypes = []
            lib.fm_cs_version.restype = ctypes.c_uint32
            if int(lib.fm_cs_version()) != _EXPECTED_STORE_ABI:
                continue

            lib.fm_cs_free_buf.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            lib.fm_cs_free_buf.restype = None
            lib.fm_cs_free.argtypes = [ctypes.c_void_p]
            lib.fm_cs_free.restype = None

            lib.fm_cs_build_from_packed.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
            lib.fm_cs_build_from_packed.restype = ctypes.c_int32
            lib.fm_cs_from_wire.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
            lib.fm_cs_from_wire.restype = ctypes.c_int32
            lib.fm_cs_to_wire.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t)]
            lib.fm_cs_to_wire.restype = ctypes.c_int32

            lib.fm_cs_get_count.argtypes = [ctypes.c_void_p]
            lib.fm_cs_get_count.restype = ctypes.c_uint32
            lib.fm_cs_get_club_count.argtypes = [ctypes.c_void_p]
            lib.fm_cs_get_club_count.restype = ctypes.c_uint32
            lib.fm_cs_memory_bytes.argtypes = [ctypes.c_void_p, ctypes.c_uint8]
            lib.fm_cs_memory_bytes.restype = ctypes.c_uint64
            lib.fm_cs_release_caches.argtypes = [ctypes.c_void_p]
            lib.fm_cs_release_caches.restype = None
            lib.fm_cs_set_min_pos_rating.argtypes = [ctypes.c_void_p, ctypes.c_uint8]
            lib.fm_cs_set_min_pos_rating.restype = None
            if hasattr(lib, "fm_cs_get_min_pos_rating"):
                lib.fm_cs_get_min_pos_rating.argtypes = [ctypes.c_void_p]
                lib.fm_cs_get_min_pos_rating.restype = ctypes.c_uint8

            lib.fm_cs_get_meta_json.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t)]
            lib.fm_cs_get_meta_json.restype = ctypes.c_int32
            lib.fm_cs_set_meta_json.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
            lib.fm_cs_set_meta_json.restype = ctypes.c_int32
            lib.fm_cs_get_dict.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t)]
            lib.fm_cs_get_dict.restype = ctypes.c_int32

            lib.fm_cs_build_slab.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            lib.fm_cs_build_slab.restype = ctypes.c_int32

            lib.fm_cs_has_derived.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_char_p, ctypes.c_size_t]
            lib.fm_cs_has_derived.restype = ctypes.c_uint8
            lib.fm_cs_set_derived_dev.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_char_p]
            lib.fm_cs_set_derived_dev.restype = ctypes.c_int32
            lib.fm_cs_set_derived_dwrs_sum.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
            lib.fm_cs_set_derived_dwrs_sum.restype = ctypes.c_int32
            lib.fm_cs_set_derived_dwrs_direct.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
            lib.fm_cs_set_derived_dwrs_direct.restype = ctypes.c_int32

            lib.fm_cs_update_season_stats.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t,
            ]
            lib.fm_cs_update_season_stats.restype = ctypes.c_int32
            lib.fm_cs_find_uid.argtypes = [ctypes.c_void_p, ctypes.c_int64]
            lib.fm_cs_find_uid.restype = ctypes.c_int64

            lib.fm_cs_decode_col_i64.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64), ctypes.POINTER(ctypes.c_uint8),
            ]
            lib.fm_cs_decode_col_i64.restype = ctypes.c_int32
            lib.fm_cs_filter_numeric.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_uint8, ctypes.c_double, ctypes.c_uint8, ctypes.c_double,
                ctypes.c_double, ctypes.c_void_p,
            ]
            lib.fm_cs_filter_numeric.restype = ctypes.c_int32
            lib.fm_cs_topk.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_void_p,
            ]
            lib.fm_cs_topk.restype = ctypes.c_int32

            lib.fm_cs_filter_scope_my_club.argtypes = [ctypes.c_void_p, ctypes.c_int64, ctypes.c_void_p]
            lib.fm_cs_filter_scope_my_club.restype = ctypes.c_int32
            lib.fm_cs_filter_export_uids.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
            lib.fm_cs_filter_export_uids.restype = ctypes.c_int32
            lib.fm_cs_filter_flags_adv.argtypes = [
                ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8,
                ctypes.c_uint8, ctypes.c_int64, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_void_p,
            ]
            lib.fm_cs_filter_flags_adv.restype = ctypes.c_int32
            lib.fm_cs_filter_hg_club.argtypes = [ctypes.c_void_p, ctypes.c_int64, ctypes.c_void_p]
            lib.fm_cs_filter_hg_club.restype = ctypes.c_int32
            lib.fm_cs_filter_pos_group.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
            lib.fm_cs_filter_pos_group.restype = ctypes.c_int32
            lib.fm_cs_filter_skills.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint8, ctypes.c_void_p]
            lib.fm_cs_filter_skills.restype = ctypes.c_int32
            lib.fm_cs_filter_search.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_uint8, ctypes.c_uint8, ctypes.c_int64, ctypes.c_void_p,
            ]
            lib.fm_cs_filter_search.restype = ctypes.c_int32
            lib.fm_cs_filter_idx_set.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint8, ctypes.c_void_p]
            lib.fm_cs_filter_idx_set.restype = ctypes.c_int32
            lib.fm_cs_filter_hg_nation.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int32,
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
            ]
            lib.fm_cs_filter_hg_nation.restype = ctypes.c_int32
            lib.fm_cs_filter_date_text.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
            lib.fm_cs_filter_date_text.restype = ctypes.c_int32
            lib.fm_cs_filter_on_loan_flag.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_void_p]
            lib.fm_cs_filter_on_loan_flag.restype = ctypes.c_int32

            lib.fm_cs_predecode_begin.argtypes = [ctypes.c_void_p]
            lib.fm_cs_predecode_begin.restype = ctypes.c_void_p
            lib.fm_cs_predecode_end.argtypes = [ctypes.c_void_p]
            lib.fm_cs_predecode_end.restype = None
            lib.fm_cs_hydrate_rows.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_hydrate_rows.restype = ctypes.c_int32
            lib.fm_cs_hydrate_rows_ex.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                ctypes.c_uint8, ctypes.c_uint8,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_hydrate_rows_ex.restype = ctypes.c_int32
            lib.fm_cs_pick_names_nul.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_pick_names_nul.restype = ctypes.c_int32

            # Native Parallel Full Season-Stats Decoder & Zero-Dict Analytics (ABI v2)
            lib.fm_cs_attach_stats_frame.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
            ]
            lib.fm_cs_attach_stats_frame.restype = ctypes.c_int32
            lib.fm_cs_attach_stats_raw.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint16,
            ]
            lib.fm_cs_attach_stats_raw.restype = ctypes.c_int32
            lib.fm_cs_stats_meta.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint64),
            ]
            lib.fm_cs_stats_meta.restype = ctypes.c_uint8
            lib.fm_cs_stats_release_cache.argtypes = [ctypes.c_void_p]
            lib.fm_cs_stats_release_cache.restype = None
            lib.fm_cs_stats_query_table.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint8,
                ctypes.c_uint16, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_int32, ctypes.c_uint8, ctypes.c_uint8,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_stats_query_table.restype = ctypes.c_int32
            lib.fm_cs_stats_query_table_ex.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint8,
                ctypes.c_uint16, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_int32, ctypes.c_uint8, ctypes.c_uint8,
                ctypes.c_uint8, ctypes.c_void_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_stats_query_table_ex.restype = ctypes.c_int32
            lib.fm_cs_stats_scatter.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint8,
                ctypes.c_uint16, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_uint8, ctypes.c_uint8,
                ctypes.c_uint8, ctypes.c_float, ctypes.c_uint8, ctypes.c_float,
                ctypes.c_uint8, ctypes.c_float, ctypes.c_uint8, ctypes.c_float,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_stats_scatter.restype = ctypes.c_int32
            lib.fm_cs_stats_scatter_ex.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint8,
                ctypes.c_uint16, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_uint8, ctypes.c_uint8,
                ctypes.c_uint8, ctypes.c_float, ctypes.c_uint8, ctypes.c_float,
                ctypes.c_uint8, ctypes.c_float, ctypes.c_uint8, ctypes.c_float,
                ctypes.c_uint8, ctypes.c_void_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_stats_scatter_ex.restype = ctypes.c_int32
            lib.fm_cs_stats_player_brief.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_stats_player_brief.restype = ctypes.c_int32
            lib.fm_cs_stats_player_modal.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint8,
                ctypes.c_void_p, ctypes.c_size_t,
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_stats_player_modal.restype = ctypes.c_int32
            lib.fm_cs_stats_search_compare.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint8,
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_stats_search_compare.restype = ctypes.c_int32

            # Native Parallel Club Manager Scanner, Club Colors & Zero-Dict Clubs Analytics
            lib.fm_cs_scan_club_managers.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                ctypes.c_void_p, ctypes.c_size_t,
                ctypes.c_void_p, ctypes.c_size_t,
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_scan_club_managers.restype = ctypes.c_int32
            lib.fm_cs_scan_club_colors.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_scan_club_colors.restype = ctypes.c_int32
            lib.fm_cs_set_club_colors.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
            lib.fm_cs_set_club_colors.restype = ctypes.c_int32
            lib.fm_cs_get_club_colors.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_get_club_colors.restype = ctypes.c_int32
            lib.fm_cs_clubs_attach_meta.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
            lib.fm_cs_clubs_attach_meta.restype = ctypes.c_int32
            lib.fm_cs_clubs_has_meta.argtypes = [ctypes.c_void_p]
            lib.fm_cs_clubs_has_meta.restype = ctypes.c_uint8
            lib.fm_cs_clubs_release_cache.argtypes = [ctypes.c_void_p]
            lib.fm_cs_clubs_release_cache.restype = None
            lib.fm_cs_clubs_query.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_int32, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_int8, ctypes.c_uint32, ctypes.c_uint8, ctypes.c_uint8,
                ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_clubs_query.restype = ctypes.c_int32
            lib.fm_cs_clubs_facets.argtypes = [
                ctypes.c_void_p, ctypes.c_int8, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t),
            ]
            lib.fm_cs_clubs_facets.restype = ctypes.c_int32
            return lib
        except OSError as exc:
            last_err = exc
            continue
    raise RuntimeError(
        f"Native Rust store library fm_compact_store not found in {NATIVE_DIRS}"
        + (f" ({last_err})" if last_err else "")
    )


_RLIB: Any | None = None
_RLIB_LOCK = threading.Lock()


def _rlib() -> Any:
    global _RLIB
    if _RLIB is None:
        with _RLIB_LOCK:
            if _RLIB is None:
                _RLIB = _load_rust_store_lib()
    return _RLIB


def _take_rust_bytes(ptr: ctypes.c_void_p, length: int) -> bytes:
    if not ptr.value or length <= 0:
        return b""
    try:
        return ctypes.string_at(ptr.value, length)
    finally:
        _rlib().fm_cs_free_buf(ptr, length)


def _enc_iso_date_u16(s: str) -> int:
    if not s or len(s) < 10:
        return 0
    try:
        d = dt.date.fromisoformat(s[:10]).toordinal() - _DATE_EPOCH_ORD + 1
        return d if 1 <= d <= 65535 else 0
    except ValueError:
        return 0


@lru_cache(maxsize=8192)
def _dec_iso_date_u16(v: int) -> str:
    if v <= 0:
        return ""
    return dt.date.fromordinal(_DATE_EPOCH_ORD + v - 1).isoformat()


@lru_cache(maxsize=8192)
def _enc_ymd_int_u16(ymd: int) -> int:
    if ymd <= 0:
        return 0
    y = ymd // 10_000
    m = (ymd // 100) % 100
    d = ymd % 100
    try:
        v = dt.date(y, m, d).toordinal() - _DATE_EPOCH_ORD + 1
        return v if 1 <= v <= 65535 else 0
    except ValueError:
        return 0


_SEARCH_FOLD_TABLE = str.maketrans({
    "ß": "ss", "ẞ": "ss",
    "ı": "i", "İ": "i",
    "ø": "o", "Ø": "o",
    "ł": "l", "Ł": "l",
    "đ": "d", "Đ": "d",
    "æ": "ae", "Æ": "ae",
    "œ": "oe", "Œ": "oe",
})


def _fold_search_text(s: str) -> str:
    if not s:
        return ""
    if s.isascii():
        return s.lower()
    t = s.translate(_SEARCH_FOLD_TABLE).lower()
    return "".join(ch for ch in unicodedata.normalize("NFKD", t) if not ("\u0300" <= ch <= "\u036f"))


def clear_module_caches() -> None:
    """Clear bounded Python LRU caches in compact_store when idling."""
    _dec_iso_date_u16.cache_clear()
    _enc_ymd_int_u16.cache_clear()
    _nation_meta_for_raw.cache_clear()


# Exact 56 raw FM27 season-stats field names matching rust_compact_store/src/stats.rs indices 0..55
RAW_STATS_FIELDS: tuple[str, ...] = (
    "minutes", "starts", "substitute_appearances", "rated_appearances", "_rating_sum",
    "player_of_the_match", "yellow_cards", "red_cards", "fouls_made", "fouls_against", "offsides",
    "goals", "assists", "expected_goals", "non_penalty_expected_goals", "expected_assists",
    "shots", "shots_on_target", "shots_outside_box", "clear_cut_chances_created", "dribbles",
    "penalties_scored", "free_kick_shots",
    "passes_attempted", "passes_completed", "progressive_passes", "key_passes", "open_play_key_passes",
    "crosses_attempted", "crosses_completed", "open_play_crosses_attempted", "open_play_crosses_completed",
    "tackles_attempted", "tackles_completed", "key_tackles", "interceptions",
    "pressures_attempted", "pressures_completed", "blocks", "shots_blocked", "clearances",
    "aerial_challenges_attempted", "headers_won", "key_headers", "possession_won", "possession_lost",
    "mistakes_leading_to_goal",
    "clean_sheets", "goals_allowed", "expected_goals_prevented",
    "saves_held", "saves_parried", "saves_tipped", "shots_on_target_faced",
    "distance_km", "high_intensity_sprints",
)

_SLOT_KIND_TO_ID: dict[str, int] = {
    "league": 1,
    "cup": 2,
    "continental": 3,
    "international": 4,
    "overall": 5,
    "calendar_year_overall": 6,
}

_FMT_TO_WIDTH_SIGNED: dict[str, tuple[int, int]] = {
    "B": (1, 0),
    "b": (1, 1),
    "H": (2, 0),
    "h": (2, 1),
    "I": (4, 0),
    "i": (4, 1),
}


def pack_season_full_layout_blob(season_layout: Any) -> bytes:
    """Serialize fmsave SeasonStatsLayout dynamically for Rust SeasonFullLayout::parse (0 hardcoded offsets!)."""
    unsup_set = set(getattr(season_layout, "unsupported_fields", ()) or ())

    by_name: dict[str, tuple[int, int, int, int]] = {}
    by_off: dict[int, int] = {}

    def _register_entries(entries: Any, extra_flag: int) -> None:
        for entry in entries or ():
            if not isinstance(entry, (tuple, list)) or len(entry) < 4:
                continue
            name, offset, code, unit = entry[:4]
            ws = _FMT_TO_WIDTH_SIGNED.get(str(code))
            if ws is None:
                continue
            w, sgn = ws
            off_i = int(offset)
            by_off[off_i] = w
            fl = (1 if sgn else 0) | extra_flag
            by_name[str(name)] = (off_i, w, fl, max(1, int(unit or 1)))

    _register_entries(getattr(season_layout, "fields", ()), 0)
    _register_entries(getattr(season_layout, "outfield_fields", ()), 2)
    _register_entries(getattr(season_layout, "goalkeeper_fields", ()), 4)

    rs_off = int(getattr(season_layout, "rating_sum_offset", 0))
    rs_w = by_off.get(rs_off, 2)
    ra_off = int(getattr(season_layout, "rated_appearances_offset", 0))
    ra_w = by_off.get(ra_off, 1)

    marker = bytes(season_layout.line_marker)
    slot_bytes = bytes(
        _SLOT_KIND_TO_ID.get(str(getattr(k, "value", k)).lower(), 0)
        for k in season_layout.slot_kinds
    )

    parts: list[bytes] = [
        struct.pack(
            "<14HBB",
            int(season_layout.section_schema),
            int(season_layout.line_bytes),
            int(season_layout.header_bytes),
            int(season_layout.block_bytes),
            int(season_layout.footer_bytes),
            int(season_layout.own_slots),
            int(season_layout.other_team_slots),
            int(season_layout.other_team_lead_bytes),
            int(season_layout.maximum_other_teams),
            int(season_layout.maximum_rating_items),
            int(season_layout.rating_item_bytes),
            int(season_layout.maximum_form_entries),
            int(season_layout.form_entry_bytes),
            max(1, int(getattr(season_layout, "rating_scale", 10) or 10)),
            1 if getattr(season_layout, "require_unique_keys", True) else 0,
            len(marker),
        ),
        marker,
        bytes((len(slot_bytes),)),
        slot_bytes,
    ]

    pack_f = struct.Struct("<HBBH").pack
    for fname in RAW_STATS_FIELDS:
        if fname == "_rating_sum":
            parts.append(pack_f(rs_off, rs_w, 0, 1))
            continue
        if fname in unsup_set:
            parts.append(pack_f(0, 0, 0, 1))
            continue
        hit = by_name.get(fname)
        if hit is None:
            if fname == "rated_appearances":
                parts.append(pack_f(ra_off, ra_w, 0, 1))
            else:
                parts.append(pack_f(0, 0, 0, 1))
            continue
        off_i, w, fl, unit = hit
        parts.append(pack_f(off_i, w, fl, unit))

    return b"".join(parts)


def _age_from_bdate_u16(b_u16: int, ref_y: int, ref_m: int, ref_d: int) -> int:
    if b_u16 <= 0:
        return 0xFF
    bd = dt.date.fromordinal(_DATE_EPOCH_ORD + b_u16 - 1)
    age = ref_y - bd.year - ((ref_m, ref_d) < (bd.month, bd.day))
    return max(0, min(127, age))


def _parse_game_date_ymd(meta: dict[str, str]) -> tuple[int, int, int] | None:
    raw = str(meta.get("game_date") or "").strip()
    if len(raw) < 10 or raw == "None":
        return None
    try:
        d = dt.date.fromisoformat(raw[:10])
        return d.year, d.month, d.day
    except ValueError:
        return None


@lru_cache(maxsize=4096)
def _nation_meta_for_raw(raw: str) -> tuple[str, str, str, str]:
    if not raw:
        return "", "", "", ""
    n_ids = tuple(int(t) for tok in raw.split(",") if (t := tok.strip()).isascii() and t.isdigit())
    nf, nc, nk, ns, _ = _si._nations_tuple_meta(n_ids)
    return nf, nc, nk, ns


def _matching_nul_indices(raw: bytes, pred: Any) -> list[int]:
    out: list[int] = []
    start = 0
    raw_len = len(raw)
    find = raw.find
    idx = 0
    while True:
        end = find(b"\x00", start)
        if end < 0:
            if pred(raw[start:].decode("utf-8", errors="replace")):
                out.append(idx)
            break
        if pred(raw[start:end].decode("utf-8", errors="replace")):
            out.append(idx)
        idx += 1
        start = end + 1
        if start > raw_len:
            break
    return out


def _pick_from_nul(raw: bytes, idxs: Sequence[int]) -> list[str]:
    if not idxs:
        return []
    wanted = sorted(set(idxs))
    max_w = wanted[-1]
    found: dict[int, str] = {}
    w_pos = 0
    w_len = len(wanted)
    target = wanted[0]
    start = 0
    raw_len = len(raw)
    find = raw.find
    for cur in range(max_w + 1):
        end = find(b"\x00", start)
        if end < 0:
            end = raw_len
        if cur == target:
            found[cur] = raw[start:end].decode("utf-8", errors="replace")
            w_pos += 1
            if w_pos >= w_len:
                break
            target = wanted[w_pos]
        start = end + 1
        if start > raw_len:
            break
    return [found.get(i, "") for i in idxs]


def _ptr_of(buf: Any) -> ctypes.c_void_p:
    if isinstance(buf, array):
        addr, _ = buf.buffer_info()
        return ctypes.c_void_p(addr)
    if isinstance(buf, bytearray):
        return ctypes.c_void_p(ctypes.addressof((ctypes.c_char * len(buf)).from_buffer(buf)))
    raise TypeError(f"Unsupported mutable buffer type: {type(buf)}")


class CompactPlayerStore:
    """Strictly Rust-resident (FMCS07) compressed in-memory player database.

    100% of compressed columns, dictionaries, PAQ/CM & rANS bitstreams, 8-regime OMP-10 DAG
    weights/tables, and evictable derived DWRS/dev caches live inside Rust heap Vec<u8>s.
    Python holds only an 8-byte opaque handle + tiny metadata dict.
    """

    def __init__(self, handle: int, meta: dict[str, str] | None = None) -> None:
        lib = _rlib()
        self._handle_lock = threading.RLock()
        self._handle: int = int(handle)
        self.count: int = int(lib.fm_cs_get_count(ctypes.c_void_p(self._handle)))
        self.club_count: int = int(lib.fm_cs_get_club_count(ctypes.c_void_p(self._handle)))
        if meta is None:
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            lib.fm_cs_get_meta_json(ctypes.c_void_p(self._handle), ctypes.byref(p), ctypes.byref(ln))
            raw = _take_rust_bytes(p, int(ln.value))
            self.meta: dict[str, str] = json.loads(raw.decode("utf-8")) if raw else {}
        else:
            self.meta = dict(meta)
        if hasattr(lib, "fm_cs_get_min_pos_rating"):
            self._min_pos_rating: int = max(1, min(20, int(lib.fm_cs_get_min_pos_rating(ctypes.c_void_p(self._handle)))))
        else:
            self._min_pos_rating = 15
        self._club_squad_agg_cache: dict[tuple[int, str], dict[int, dict[str, Any]]] = {}

    def _require_handle(self) -> int:
        h = getattr(self, "_handle", 0)
        if not h:
            raise RuntimeError("CompactPlayerStore is closed")
        return h

    def set_min_pos_rating(self, min_pos: int) -> None:
        mp = max(1, min(20, int(min_pos)))
        with self._handle_lock:
            self._min_pos_rating = mp
            if self._handle:
                _rlib().fm_cs_set_min_pos_rating(ctypes.c_void_p(self._handle), mp)

    def close(self) -> None:
        lock = getattr(self, "_handle_lock", None)
        if lock is not None:
            lock.acquire()
        try:
            self._club_colors_cache = None
            self._club_names_cache = None
            self._on_loan_uids_cache = None
            if hasattr(self, "_club_squad_agg_cache"):
                self._club_squad_agg_cache.clear()
            h = getattr(self, "_handle", 0)
            if h and _RLIB is not None:
                self._handle = 0
                try:
                    _RLIB.fm_cs_free(ctypes.c_void_p(h))
                except Exception:
                    pass
        finally:
            if lock is not None:
                lock.release()

    def __del__(self) -> None:
        self.close()

    def memory_bytes(self) -> int:
        with self._handle_lock:
            return int(_rlib().fm_cs_memory_bytes(ctypes.c_void_p(self._handle), 0)) if self._handle else 0

    def core_memory_bytes(self) -> int:
        with self._handle_lock:
            return int(_rlib().fm_cs_memory_bytes(ctypes.c_void_p(self._handle), 1)) if self._handle else 0

    def release_caches(self) -> None:
        with self._handle_lock:
            self._club_colors_cache = None
            self._club_names_cache = None
            self._on_loan_uids_cache = None
            if hasattr(self, "_club_squad_agg_cache"):
                self._club_squad_agg_cache.clear()
            if self._handle:
                _rlib().fm_cs_release_caches(ctypes.c_void_p(self._handle))
        clear_module_caches()

    def _dec_nul(self, name: str) -> bytes:
        with self._handle_lock:
            h = self._require_handle()
            nb = name.encode("utf-8")
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            _rlib().fm_cs_get_dict(ctypes.c_void_p(h), nb, len(nb), ctypes.byref(p), ctypes.byref(ln))
            return _take_rust_bytes(p, int(ln.value))

    def _decode_col_i64(self, col_code: int, sub_idx: int = 0) -> tuple[array, int | None]:
        with self._handle_lock:
            h = self._require_handle()
            if self.count == 0:
                return array("q"), None
            out = array("q", [0]) * self.count
            nv = ctypes.c_int64(0)
            hn = ctypes.c_uint8(0)
            rc = _rlib().fm_cs_decode_col_i64(
                ctypes.c_void_p(h), col_code, sub_idx,
                _ptr_of(out), ctypes.byref(nv), ctypes.byref(hn),
            )
            if rc != 0:
                return array("q"), None
            return out, (int(nv.value) if hn.value else None)

    def _filter_idx_set(self, col_code: int, idxs: Sequence[int], m_ptr: ctypes.c_void_p, *, invert: bool = False) -> None:
        with self._handle_lock:
            h = self._require_handle()
            arr = array("I", idxs)
            ap = _ptr_of(arr) if len(arr) else None
            _rlib().fm_cs_filter_idx_set(ctypes.c_void_p(h), col_code, ap, len(arr), 1 if invert else 0, m_ptr)

    # ------------------------------------------------------------------
    # Construction from row stream or SQLite .db (all compression in Rust!)
    # ------------------------------------------------------------------

    @classmethod
    def from_rows(cls, rows_iter: Iterable[tuple[Any, ...]], meta: dict[str, str]) -> CompactPlayerStore:
        lib = _rlib()
        uids = array("q")
        suid_diffs = array("q")
        names: list[bytes] = []
        ages = bytearray()
        bdates = array("H")

        club_map: dict[tuple[str, int | None, int | None], int] = {}
        club_names: list[bytes] = []
        club_uids = array("q")
        club_reps = array("i")
        club_idxs = array("I")

        flags = bytearray()
        nat_ids: list[bytes] = []
        hg_nat: list[bytes] = []
        hg_club: list[bytes] = []
        heights = array("H")
        lfoot = bytearray()
        rfoot = bytearray()
        loan_parents = array("q")
        values = array("q")
        rc_nums = array("q")
        rc_infos: list[bytes] = []
        wages_wk = array("q")
        cends = array("H")
        sq_stats: list[bytes] = []

        caps = array("H")
        apps = array("H")
        goals = array("H")
        assists = array("H")
        avgrs = array("h")

        cas = array("H")
        pa_diffs = array("h")
        pc_raws = array("h")
        pers_bufs = [bytearray() for _ in range(len(_PERS_COLS))]
        rep_curr = array("i")
        rep_home = array("i")
        rep_world = array("i")
        rep_bucket = bytearray()
        attr_cols = [bytearray() for _ in range(ATTR_VEC_LEN)]
        pos_cols = [bytearray() for _ in range(14)]
        skills_ba = bytearray()

        c_uid = _COL_POS["uid"]
        c_suid = _COL_POS["save_uid"]
        c_name = _COL_POS["name"]
        c_age = _COL_POS["age"]
        c_bdate = _COL_POS["birth_date"]
        c_club = _COL_POS["club"]
        c_cuid = _COL_POS["club_uid"]
        c_free = _COL_POS["is_free"]
        c_gen = _COL_POS["gender"]
        c_nids = _COL_POS["nation_ids"]
        c_hgn = _COL_POS["hg_nation_ids"]
        c_hgc = _COL_POS["hg_club_uids"]
        c_h = _COL_POS["height_num"]
        c_lf = _COL_POS["left_foot"]
        c_rf = _COL_POS["right_foot"]
        c_loan = _COL_POS["on_loan"]
        c_lp = _COL_POS["loan_parent_club_uid"]
        c_val = _COL_POS["value_num"]
        c_rcn = _COL_POS["release_clause_num"]
        c_rci = _COL_POS["release_clause_info"]
        c_wwk = _COL_POS["wage_wk_num"]
        c_cend = _COL_POS["contract_end_str"]
        c_sq = _COL_POS["squad_status"]
        c_caps = _COL_POS["caps"]
        c_apps = _COL_POS["apps"]
        c_goals = _COL_POS["goals"]
        c_assists = _COL_POS["assists"]
        c_avgr = _COL_POS["avg_rating"]
        c_ca = _COL_POS["ca"]
        c_pa = _COL_POS["pa"]
        c_pers0 = _COL_POS["prof"]
        c_rc = _COL_POS["rep_current"]
        c_rh = _COL_POS["rep_home"]
        c_rw = _COL_POS["rep_world"]
        c_rb = _COL_POS["rep_bucket"]
        c_crep = _COL_POS["club_reputation"]
        c_avec = _COL_POS["attr_vec"]
        c_ptup = _COL_POS["pos_tuple"]
        c_dinv = _COL_POS["dev_inputs"]
        c_sk = _COL_POS["skill_ids"]

        game_ymd = _parse_game_date_ymd(meta)
        age_exact = game_ymd is not None
        n = 0

        for row in rows_iter:
            n += 1
            u = int(row[c_uid])
            su = int(row[c_suid])
            uids.append(u)
            suid_diffs.append(su - u)
            names.append(str(row[c_name] or "").encode("utf-8"))
            ag = row[c_age]
            ag_b = 0xFF if ag is None else (max(0, min(127, int(ag))) & 0xFF)
            ages.append(ag_b)
            bd_u16 = _enc_iso_date_u16(str(row[c_bdate] or ""))
            bdates.append(bd_u16)
            if age_exact and game_ymd is not None:
                if _age_from_bdate_u16(bd_u16, game_ymd[0], game_ymd[1], game_ymd[2]) != ag_b:
                    age_exact = False

            cname_s = str(row[c_club] or "Free Agent")
            cuid_v = None if row[c_cuid] is None else int(row[c_cuid])
            crep_v = None if row[c_crep] is None else int(row[c_crep])
            ckey = (cname_s, cuid_v, crep_v)
            cidx = club_map.get(ckey)
            if cidx is None:
                cidx = len(club_names)
                club_map[ckey] = cidx
                club_names.append(cname_s.encode("utf-8"))
                club_uids.append(_INT64_NONE if cuid_v is None else cuid_v)
                club_reps.append(_INT32_NONE if crep_v is None else crep_v)
            club_idxs.append(cidx)

            gen_raw = -1 if row[c_gen] is None else int(row[c_gen])
            gen_enc = 1 if gen_raw == 0 else (2 if gen_raw == 1 else 0)
            fl = (1 if row[c_free] else 0) | (gen_enc << _FLAG_GENDER_SHIFT) | (_FLAG_ON_LOAN if row[c_loan] else 0)

            dblob = row[c_dinv]
            if dblob and len(dblob) == 28:
                din = _UNPACK_DEV_14H(dblob)
                pc_raws.append(din[2])
                if din[4]:
                    fl |= _FLAG_PERS_KNOWN
            else:
                pc_raws.append(_INT16_NONE)

            sk = row[c_sk]
            if sk is None:
                fl |= _FLAG_SKILLS_NONE
                skills_ba.append(0)
            else:
                skb = bytes(sk)[:255]
                skills_ba.append(len(skb))
                if skb:
                    skills_ba.extend(skb)

            rcn = row[c_rcn]
            if rcn is None:
                fl |= _FLAG_RC_NONE
                rc_nums.append(-1)
            else:
                rc_nums.append(int(rcn))

            avgr = row[c_avgr]
            if avgr is None:
                fl |= _FLAG_AVGR_NONE
                avgrs.append(0)
            else:
                avgrs.append(max(-32767, min(32767, int(round(float(avgr) * 100.0)))))

            flags.append(fl)
            nat_ids.append(str(row[c_nids] or "").encode("utf-8"))
            hg_nat.append(str(row[c_hgn] or "").encode("utf-8"))
            hg_club.append(str(row[c_hgc] or "").encode("utf-8"))
            heights.append(max(0, min(65535, int(row[c_h] or 0))))
            lfoot.append(max(0, min(255, int(row[c_lf] or 0))))
            rfoot.append(max(0, min(255, int(row[c_rf] or 0))))
            lp = row[c_lp]
            loan_parents.append(_INT64_NONE if lp is None else int(lp))
            values.append(int(row[c_val]) if row[c_val] is not None else -1)
            rc_infos.append(str(row[c_rci] or "").encode("utf-8"))
            wages_wk.append(int(row[c_wwk] or 0))
            cends.append(_enc_iso_date_u16(str(row[c_cend] or "")))
            sq_stats.append(str(row[c_sq] or "").encode("utf-8"))

            caps.append(max(0, min(65535, int(row[c_caps] or 0))))
            apps.append(max(0, min(65535, int(row[c_apps] or 0))))
            goals.append(max(0, min(65535, int(row[c_goals] or 0))))
            assists.append(max(0, min(65535, int(row[c_assists] or 0))))

            ca_v = max(0, min(65535, int(row[c_ca] or 0)))
            cas.append(ca_v)
            pa_v = -1 if row[c_pa] is None else max(-1, min(32767, int(row[c_pa])))
            pa_diffs.append(_INT16_NONE if pa_v < 0 else max(-32767, min(32767, pa_v - ca_v)))

            for pi in range(len(_PERS_COLS)):
                pv = row[c_pers0 + pi]
                pers_bufs[pi].append(max(0, min(255, int(10 if pv is None else pv))))

            rep_curr.append(_INT32_NONE if row[c_rc] is None else max(-2147483647, min(2147483647, int(row[c_rc]))))
            rep_home.append(_INT32_NONE if row[c_rh] is None else max(-2147483647, min(2147483647, int(row[c_rh]))))
            rep_world.append(_INT32_NONE if row[c_rw] is None else max(-2147483647, min(2147483647, int(row[c_rw]))))
            rb = row[c_rb]
            rep_bucket.append((_INT8_NONE if rb is None else max(-127, min(127, int(rb)))) & 0xFF)

            av = row[c_avec]
            if av and len(av) >= ATTR_VEC_LEN:
                for k in range(ATTR_VEC_LEN):
                    attr_cols[k].append(av[k])
            else:
                for k in range(ATTR_VEC_LEN):
                    attr_cols[k].append(0)

            pt = row[c_ptup]
            if pt and len(pt) >= 14:
                for k in range(14):
                    pos_cols[k].append(pt[k])
            else:
                for k in range(14):
                    pos_cols[k].append(0)

        out_meta = dict(meta)
        out_meta["player_count"] = str(n)
        meta_json = json.dumps(out_meta, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        gy, gm, gd = game_ymd if game_ymd is not None else (0, 0, 0)

        parts: list[bytes] = [
            struct.pack(
                "<IIBBiBB4B",
                n, len(club_names), 1 if age_exact else 0, 1 if game_ymd is not None else 0,
                gy, gm, gd, _IDX_PACE, _IDX_ACC, _IDX_STA, _IDX_JMP,
            )
        ]

        def _add(b: bytes) -> None:
            parts.append(struct.pack("<I", len(b)))
            parts.append(b)

        _add(meta_json)
        _add(uids.tobytes())
        _add(suid_diffs.tobytes())
        _add(b"\x00".join(names))
        _add(bytes(ages))
        _add(bdates.tobytes())
        _add(club_idxs.tobytes())
        _add(b"\x00".join(club_names))
        _add(club_uids.tobytes())
        _add(club_reps.tobytes())
        _add(bytes(flags))
        _add(b"\x00".join(nat_ids))
        _add(b"\x00".join(hg_nat))
        _add(b"\x00".join(hg_club))
        _add(heights.tobytes())
        _add(bytes(lfoot))
        _add(bytes(rfoot))
        _add(loan_parents.tobytes())
        _add(values.tobytes())
        _add(rc_nums.tobytes())
        _add(b"\x00".join(rc_infos))
        _add(wages_wk.tobytes())
        _add(cends.tobytes())
        _add(b"\x00".join(sq_stats))
        _add(caps.tobytes())
        _add(apps.tobytes())
        _add(goals.tobytes())
        _add(assists.tobytes())
        _add(avgrs.tobytes())
        _add(cas.tobytes())
        _add(pa_diffs.tobytes())
        _add(pc_raws.tobytes())
        _add(b"".join(bytes(pb) for pb in pers_bufs))
        _add(rep_curr.tobytes())
        _add(rep_home.tobytes())
        _add(rep_world.tobytes())
        _add(bytes(rep_bucket))
        _add(b"".join(bytes(ac) for ac in attr_cols))
        _add(b"".join(bytes(pc) for pc in pos_cols))
        _add(bytes(skills_ba))

        packed = b"".join(parts)
        del parts
        h_out = ctypes.c_void_p()
        rc = lib.fm_cs_build_from_packed(packed, len(packed), ctypes.byref(h_out))
        del packed
        if rc != 0 or not h_out.value:
            raise RuntimeError(f"Rust fm_cs_build_from_packed failed (rc={rc})")
        return cls(int(h_out.value), meta=out_meta)

    @classmethod
    def from_rust_decode(
        cls,
        rows_b: bytes,
        var_b: bytes,
        attr_b: bytes,
        pos_b: bytes,
        count: int,
        clubs: Sequence[Any],
        club_genders: dict[int, int],
        stats_by_pindex: dict[int, tuple[int, int, int, int, float | None]],
        squad_labels: dict[int, str],
        meta: dict[str, str],
    ) -> tuple[CompactPlayerStore, array, array]:
        """Fast zero-tuple-roundtrip builder straight from decode_save_players_rust buffers.

        Eliminates 44k Python row tuple allocations, redundant UTF-8 decode/encode, redundant
        DWRS/dev precomputation, and 3M Python bytearray.append calls (C-strided transpose!).
        Returns (store, pidx_arr_u32, uid_arr_i64) for immediate stats attachment.
        """
        from rust_bridge import PLAYER_ROW_STRUCT

        lib = _rlib()
        n = int(count)
        uids = array("q")
        suids = array("q")
        suid_diffs = array("q")
        pidxs = array("I")
        names: list[bytes] = []
        ages = bytearray()
        bdates = array("H")

        club_by_uid: dict[int, tuple[bytes, int | None]] = {}
        for c in clubs:
            cuid = int(c.uid)
            cname = (c.name or "").encode("utf-8")
            crep = getattr(c, "reputation", None)
            club_by_uid[cuid] = (cname, int(crep) if crep is not None else None)
        sq_bytes: dict[int, bytes] = {k: v.encode("utf-8") for k, v in squad_labels.items()}

        club_map: dict[tuple[bytes, int | None, int | None], int] = {}
        club_names: list[bytes] = []
        club_uids = array("q")
        club_reps = array("i")
        club_idxs = array("I")

        flags = bytearray()
        nat_ids: list[bytes] = []
        hg_nat: list[bytes] = []
        hg_club: list[bytes] = []
        heights = array("H")
        lfoot = bytearray()
        rfoot = bytearray()
        loan_parents = array("q")
        values = array("q")
        rc_nums = array("q")
        rc_infos: list[bytes] = []
        wages_wk = array("q")
        cends = array("H")
        sq_stats: list[bytes] = []

        caps = array("H")
        apps = array("H")
        goals = array("H")
        assists = array("H")
        avgrs = array("h")

        cas = array("H")
        pa_diffs = array("h")
        pc_raws = array("h")
        pers_bufs = [bytearray() for _ in range(16)]
        rep_curr = array("i")
        rep_home = array("i")
        rep_world = array("i")
        rep_bucket = bytearray()
        skills_ba = bytearray()

        game_ymd = _parse_game_date_ymd(meta)
        age_exact = game_ymd is not None
        gy, gm, gd = game_ymd if game_ymd is not None else (0, 0, 0)

        var_mv = memoryview(var_b)
        _u32 = struct.Struct("<I").unpack_from
        _i32 = struct.Struct("<i").unpack_from
        _enc_ymd = _enc_ymd_int_u16
        _age_from_bd = _age_from_bdate_u16
        _trait_fn = _si._trait_bytes
        _gender_fn = _si._player_gender_code_fields
        _club_get = club_by_uid.get
        _stats_get = stats_by_pindex.get
        _sq_get = sq_bytes.get
        _club_map_get = club_map.get
        empty_stats = (0, 0, 0, 0, None)
        MISSING = 0xFFFFFFFF
        FREE_B = b"Free Agent"
        _str_enc = lambda v: str(v).encode("ascii")

        # Small local caches for nation/date ASCII bytes
        int_ascii: dict[int, bytes] = {}
        def _ib(v: int) -> bytes:
            b = int_ascii.get(v)
            if b is None:
                b = str(v).encode("ascii")
                int_ascii[v] = b
            return b

        p0, p1, p2, p3, p4, p5, p6, p7, p8, p9, p10, p11, p12, p13, p14, p15 = pers_bufs

        for rec in PLAYER_ROW_STRUCT.iter_unpack(memoryview(rows_b)):
            (
                trait_bits, rc_num_raw, export_id, save_uid, pindex,
                club_uid_raw, loan_parent_raw, val_num, wage_wk,
                birth_ymd, contract_end_ymd, ca_i, pa_val, pc_raw,
                nation_id_raw, rep_curr_i, rep_home_i, rep_world_i,
                name_off, name_len, rc_info_off, rc_info_len,
                sec_nat_off, hg_nat_off, hg_club_off, age_i,
                sec_nat_cnt, hg_nat_cnt, hg_club_cnt, height_cm,
                squad_status_raw, rep_bucket_i, left_foot_i, right_foot_i,
                on_loan_i, pers_known_i, has_traits_i, prof_i, amb_i, pres_i,
                det_i, wr_i, nf_i, inj_i, cons_i, imp_i,
                loyalty_i, adapt_i, sport_i, temper_i, controv_i, vers_i, dirt_i,
            ) = rec

            uids.append(export_id)
            suids.append(save_uid)
            suid_diffs.append(save_uid - export_id)
            pidxs.append(pindex)
            names.append(var_b[name_off : name_off + name_len] if name_len else b"")

            ag_b = 0xFF if age_i < 0 else (127 if age_i > 127 else age_i)
            ages.append(ag_b)
            bd_u16 = _enc_ymd(birth_ymd)
            bdates.append(bd_u16)
            if age_exact and _age_from_bd(bd_u16, gy, gm, gd) != ag_b:
                age_exact = False

            if club_uid_raw == MISSING:
                cuid_v = None
                cname_b = FREE_B
                crep_v = None
                is_free = 1
            else:
                cuid_v = club_uid_raw
                cinfo = _club_get(cuid_v)
                if cinfo is not None and cinfo[0]:
                    cname_b, crep_v = cinfo
                    is_free = 0
                else:
                    cname_b = FREE_B
                    crep_v = cinfo[1] if cinfo is not None else None
                    is_free = 1

            ckey = (cname_b, cuid_v, crep_v)
            cidx = _club_map_get(ckey)
            if cidx is None:
                cidx = len(club_names)
                club_map[ckey] = cidx
                club_names.append(cname_b)
                club_uids.append(_INT64_NONE if cuid_v is None else cuid_v)
                club_reps.append(_INT32_NONE if crep_v is None else crep_v)
            club_idxs.append(cidx)

            lp_v = None if loan_parent_raw == MISSING else loan_parent_raw
            loan_parents.append(_INT64_NONE if lp_v is None else lp_v)

            if hg_club_cnt:
                hg_club_vals = [
                    None if (v := _i32(var_mv, hg_club_off + k * 4)[0]) < 0 else v
                    for k in range(hg_club_cnt)
                ]
                hg_club.append(b",".join(b"None" if v is None else _ib(v) for v in hg_club_vals))
            else:
                hg_club_vals = ()
                hg_club.append(b"")

            gen_raw = _gender_fn(cuid_v, lp_v, hg_club_vals, club_genders)
            gen_enc = 1 if gen_raw == 0 else (2 if gen_raw == 1 else 0)
            fl = is_free | (gen_enc << _FLAG_GENDER_SHIFT) | (_FLAG_ON_LOAN if on_loan_i else 0)
            if pers_known_i:
                fl |= _FLAG_PERS_KNOWN
            pc_raws.append(max(-32768, min(32767, pc_raw)))

            if not has_traits_i:
                fl |= _FLAG_SKILLS_NONE
                skills_ba.append(0)
            else:
                skb = _trait_fn(trait_bits)
                skills_ba.append(len(skb))
                if skb:
                    skills_ba.extend(skb)

            if rc_num_raw < 0:
                fl |= _FLAG_RC_NONE
                rc_nums.append(-1)
            else:
                rc_nums.append(rc_num_raw)
            rc_infos.append(var_b[rc_info_off : rc_info_off + rc_info_len] if rc_info_len else b"")

            c_cap, c_app, c_gls, c_ast, c_ar = _stats_get(pindex, empty_stats)
            caps.append(65535 if c_cap > 65535 else (0 if c_cap < 0 else c_cap))
            apps.append(65535 if c_app > 65535 else (0 if c_app < 0 else c_app))
            goals.append(65535 if c_gls > 65535 else (0 if c_gls < 0 else c_gls))
            assists.append(65535 if c_ast > 65535 else (0 if c_ast < 0 else c_ast))
            if c_ar is None:
                fl |= _FLAG_AVGR_NONE
                avgrs.append(0)
            else:
                avgrs.append(max(-32767, min(32767, int(round(float(c_ar) * 100.0)))))
            flags.append(fl)

            # Nation IDs (preserves exact primary + deduplicated secondaries order)
            if not sec_nat_cnt:
                nat_ids.append(_ib(nation_id_raw) if nation_id_raw != MISSING else b"")
            else:
                sec_list = [_u32(var_mv, sec_nat_off + k * 4)[0] for k in range(sec_nat_cnt)]
                if nation_id_raw != MISSING:
                    seen_n = {nation_id_raw}
                    nb_parts = [_ib(nation_id_raw)]
                    for sn in sec_list:
                        if sn not in seen_n:
                            seen_n.add(sn)
                            nb_parts.append(_ib(sn))
                    nat_ids.append(b",".join(nb_parts))
                else:
                    nat_ids.append(b",".join(_ib(sn) for sn in dict.fromkeys(sec_list)))

            if hg_nat_cnt:
                hg_nat.append(b",".join(_ib(_u32(var_mv, hg_nat_off + k * 4)[0]) for k in range(hg_nat_cnt)))
            else:
                hg_nat.append(b"")

            heights.append(max(0, min(65535, height_cm)))
            lfoot.append(max(0, min(255, left_foot_i)))
            rfoot.append(max(0, min(255, right_foot_i)))
            values.append(val_num)
            wages_wk.append(wage_wk)
            cends.append(_enc_ymd(contract_end_ymd))
            sq_stats.append(_sq_get(squad_status_raw, b"") if squad_status_raw != 0xFFFF else b"")

            ca_cl = max(0, min(65535, ca_i))
            cas.append(ca_cl)
            pa_diffs.append(_INT16_NONE if pa_val < 0 else max(-32767, min(32767, pa_val - ca_cl)))

            p0.append(prof_i); p1.append(amb_i); p2.append(pres_i); p3.append(det_i)
            p4.append(wr_i); p5.append(nf_i); p6.append(inj_i); p7.append(cons_i)
            p8.append(imp_i); p9.append(loyalty_i); p10.append(adapt_i); p11.append(sport_i)
            p12.append(temper_i); p13.append(controv_i); p14.append(vers_i); p15.append(dirt_i)

            rep_curr.append(_INT32_NONE if rep_curr_i == MISSING else max(-2147483647, min(2147483647, rep_curr_i)))
            rep_home.append(_INT32_NONE if rep_home_i == MISSING else max(-2147483647, min(2147483647, rep_home_i)))
            rep_world.append(_INT32_NONE if rep_world_i == MISSING else max(-2147483647, min(2147483647, rep_world_i)))
            rep_bucket.append((_INT8_NONE if rep_bucket_i == 0xFFFF or rep_bucket_i < 0 else min(127, rep_bucket_i)) & 0xFF)

        # C-speed strided transpose of attr_b (n*54 -> 54*n) & pos_b (n*14 -> 14*n) — ~1.5 ms!
        attr_mv = memoryview(attr_b)
        pos_mv = memoryview(pos_b)
        attr_col_bytes = b"".join(bytes(attr_mv[k::ATTR_VEC_LEN]) for k in range(ATTR_VEC_LEN)) if n else b""
        pos_col_bytes = b"".join(bytes(pos_mv[k::14]) for k in range(14)) if n else b""

        out_meta = dict(meta)
        out_meta["player_count"] = str(n)
        meta_json = json.dumps(out_meta, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

        parts: list[bytes] = [
            struct.pack(
                "<IIBBiBB4B",
                n, len(club_names), 1 if age_exact else 0, 1 if game_ymd is not None else 0,
                gy, gm, gd, _IDX_PACE, _IDX_ACC, _IDX_STA, _IDX_JMP,
            )
        ]

        def _add(b: bytes) -> None:
            parts.append(struct.pack("<I", len(b)))
            parts.append(b)

        _add(meta_json)
        _add(uids.tobytes())
        _add(suid_diffs.tobytes())
        _add(b"\x00".join(names))
        _add(bytes(ages))
        _add(bdates.tobytes())
        _add(club_idxs.tobytes())
        _add(b"\x00".join(club_names))
        _add(club_uids.tobytes())
        _add(club_reps.tobytes())
        _add(bytes(flags))
        _add(b"\x00".join(nat_ids))
        _add(b"\x00".join(hg_nat))
        _add(b"\x00".join(hg_club))
        _add(heights.tobytes())
        _add(bytes(lfoot))
        _add(bytes(rfoot))
        _add(loan_parents.tobytes())
        _add(values.tobytes())
        _add(rc_nums.tobytes())
        _add(b"\x00".join(rc_infos))
        _add(wages_wk.tobytes())
        _add(cends.tobytes())
        _add(b"\x00".join(sq_stats))
        _add(caps.tobytes())
        _add(apps.tobytes())
        _add(goals.tobytes())
        _add(assists.tobytes())
        _add(avgrs.tobytes())
        _add(cas.tobytes())
        _add(pa_diffs.tobytes())
        _add(pc_raws.tobytes())
        _add(b"".join(bytes(pb) for pb in pers_bufs))
        _add(rep_curr.tobytes())
        _add(rep_home.tobytes())
        _add(rep_world.tobytes())
        _add(bytes(rep_bucket))
        _add(attr_col_bytes)
        _add(pos_col_bytes)
        _add(bytes(skills_ba))

        packed = b"".join(parts)
        del parts
        h_out = ctypes.c_void_p()
        rc = lib.fm_cs_build_from_packed(packed, len(packed), ctypes.byref(h_out))
        del packed
        if rc != 0 or not h_out.value:
            raise RuntimeError(f"Rust fm_cs_build_from_packed failed (rc={rc})")
        return cls(int(h_out.value), meta=out_meta), pidxs, suids

    @classmethod
    def from_sqlite(cls, db_path: Path) -> CompactPlayerStore:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            meta = dict(conn.execute("SELECT key, value FROM meta"))
            cc_b64 = meta.pop("_club_colors_zlib_b64", "")
            cur = conn.execute(f"SELECT {_si._SAVE_DB_INSERT_COLS} FROM players ORDER BY row_id")
            store = cls.from_rows(cur, meta)
        if cc_b64:
            try:
                blob = zlib.decompress(base64.b64decode(cc_b64.encode("ascii")))
                if blob:
                    store.set_club_colors_blob(blob)
            except Exception:
                pass
        return store

    def to_wire_bytes(self) -> bytes:
        with self._handle_lock:
            h = self._require_handle()
            lib = _rlib()
            mj = json.dumps(self.meta, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            lib.fm_cs_set_meta_json(ctypes.c_void_p(h), mj, len(mj))
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            rc = lib.fm_cs_to_wire(ctypes.c_void_p(h), ctypes.byref(p), ctypes.byref(ln))
            if rc != 0:
                raise RuntimeError(f"Rust fm_cs_to_wire failed (rc={rc})")
            return _take_rust_bytes(p, int(ln.value))

    @classmethod
    def from_wire_bytes(cls, data: bytes) -> CompactPlayerStore:
        h_out = ctypes.c_void_p()
        rc = _rlib().fm_cs_from_wire(data, len(data), ctypes.byref(h_out))
        if rc != 0 or not h_out.value:
            raise ValueError(f"Invalid FMCS07 wire payload (rc={rc})")
        return cls(int(h_out.value))

    # ------------------------------------------------------------------
    # Native Rust slab builder (~15 ms, 0 pymalloc!)
    # ------------------------------------------------------------------

    def build_transient_slab(self, source_key: str) -> PlayerSlab:
        with self._handle_lock:
            h = self._require_handle()
            n = self.count
            row_ids = array("I", range(1, n + 1))
            attr_ba = bytearray(n * ATTR_VEC_LEN)
            pos_ba = bytearray(n * 14)
            dev_ba = bytearray(n * 28)
            age_ba = bytearray(n)
            dense_ba = bytearray(n)
            if n > 0:
                _rlib().fm_cs_build_slab(
                    ctypes.c_void_p(h),
                    _ptr_of(attr_ba), _ptr_of(pos_ba), _ptr_of(dev_ba), _ptr_of(age_ba), _ptr_of(dense_ba),
                )
        return PlayerSlab(
            source_key=source_key,
            count=n,
            max_row_id=n,
            row_ids=row_ids,
            row_id_contiguous=True,
            row_id_to_idx=None,
            attr_buf=bytes(attr_ba),
            pos_buf=bytes(pos_ba),
            dev_buf=bytes(dev_ba),
            age_known=bytes(age_ba),
            dense_attr=bytes(dense_ba),
        )

    # ------------------------------------------------------------------
    # Evictable derived DWRS / development groups (stored in Rust!)
    # ------------------------------------------------------------------

    def prepare_and_fill_groups(
        self,
        groups: set[str],
        config: dict[str, Any],
        engine: DwrsEngine,
        *,
        parallel: ParallelEvaluator | None = None,
        source_key: str = "",
        cancel: CancelToken | None = None,
    ) -> None:
        with self._handle_lock:
            h = self._require_handle()
            lib = _rlib()
            h_ptr = ctypes.c_void_p(h)
            min_pos = max(1, min(20, int(config["dwrs"].get("min_position_rating", 15))))
            self._min_pos_rating = min_pos
            lib.fm_cs_set_min_pos_rating(h_ptr, min_pos)
            if not groups or self.count == 0:
                return
            sigs = _si._cache_signatures(config)

            stale: set[str] = set()
            for g in groups - {"position"}:
                gid = _GROUP_ID.get(g)
                if gid is None:
                    continue
                sb = sigs["lazy_" + g].encode("utf-8")
                if not lib.fm_cs_has_derived(h_ptr, gid, sb, len(sb)):
                    stale.add(g)
            if not stale:
                return
            if cancel is not None and cancel.cancelled:
                raise InterruptedError("Query cancelled")

            n = self.count
            slab = self.build_transient_slab(source_key or self.meta.get("source_key", ""))
            need_dev = "development" in stale
            dwrs_groups = stale - {"development"}

            if parallel is not None:
                dev_arr, _pos_arr, sum_arr = parallel.compute_slab_groups(
                    slab, None, engine, config["development"], stale, min_pos, cancel=cancel
                )
                if need_dev and dev_arr is not None:
                    sb = sigs["lazy_development"].encode("utf-8")
                    lib.fm_cs_set_derived_dev(h_ptr, sb, len(sb), _ptr_of(dev_arr), slab.age_known)
                    if hasattr(self, "_club_squad_agg_cache"):
                        self._club_squad_agg_cache.clear()
                if dwrs_groups and sum_arr is not None:
                    roles_nul = "\x00".join(engine.valid_roles).encode("utf-8")
                    sum_ptr = _ptr_of(sum_arr)
                    for g in dwrs_groups:
                        sb = sigs["lazy_" + g].encode("utf-8")
                        lib.fm_cs_set_derived_dwrs_sum(
                            h_ptr, _GROUP_ID[g], sb, len(sb),
                            roles_nul, len(roles_nul), sum_ptr, _GROUP_SUM_OFF[g],
                        )
            else:
                dev_cfg = config["development"]
                dev_f64 = array("d", [0.0]) * (n * 3) if need_dev else array("d")
                role_list = [""]
                role_map = {"": 0}
                dwrs_r = {g: array("I", [0]) * n for g in dwrs_groups}
                dwrs_s = {g: array("h", [_SCORE_NONE]) * n for g in dwrs_groups}
                for i in range(n):
                    if cancel is not None and (i & 1023) == 0 and cancel.cancelled:
                        raise InterruptedError("Query cancelled")
                    av = slab.attr_buf[i * ATTR_VEC_LEN : (i + 1) * ATTR_VEC_LEN]
                    pt = slab.pos_buf[i * 14 : (i + 1) * 14]
                    if need_dev and slab.age_known[i]:
                        din = _UNPACK_DEV_14H(slab.dev_buf[i * 28 : (i + 1) * 28])
                        dv = compute_development_from_inputs(din, dev_cfg, is_gk=is_gk_pos_tuple(pt))
                        o3 = 3 * i
                        dev_f64[o3] = dv.dev_probability
                        dev_f64[o3 + 1] = dv.ga_dev_probability
                        dev_f64[o3 + 2] = dv.projected_ca
                    if dwrs_groups:
                        ev = engine.evaluate_player_vec(av, pt, min_pos, include_all_roles=False, summaries=dwrs_groups)
                        summ = dict(zip(_si._SUMMARY_COLS, _si._summary_values(ev)))
                        for g in dwrs_groups:
                            rc, sc = _si._GROUP_COLUMNS[g]
                            rtxt = str(summ[rc] or "")
                            ri = role_map.get(rtxt)
                            if ri is None:
                                ri = len(role_list)
                                role_map[rtxt] = ri
                                role_list.append(rtxt)
                            dwrs_r[g][i] = ri
                            dwrs_s[g][i] = max(-32767, min(32767, int(round(float(summ[sc]) * 10.0))))
                if need_dev:
                    sb = sigs["lazy_development"].encode("utf-8")
                    lib.fm_cs_set_derived_dev(h_ptr, sb, len(sb), _ptr_of(dev_f64), slab.age_known)
                    if hasattr(self, "_club_squad_agg_cache"):
                        self._club_squad_agg_cache.clear()
                if dwrs_groups:
                    roles_nul = "\x00".join(role_list).encode("utf-8")
                    for g in dwrs_groups:
                        sb = sigs["lazy_" + g].encode("utf-8")
                        lib.fm_cs_set_derived_dwrs_direct(
                            h_ptr, _GROUP_ID[g], sb, len(sb),
                            roles_nul, len(roles_nul), _ptr_of(dwrs_r[g]), _ptr_of(dwrs_s[g]),
                        )
            del slab

    def update_season_stats(self, stats_by_save_uid: dict[int, tuple[int, int, int, int, float | None]]) -> None:
        with self._handle_lock:
            h = self._require_handle()
            if self.count == 0 or not stats_by_save_uid:
                self.meta["stats_ready"] = "1"
                return
            suids = array("q")
            caps = array("H")
            apps = array("H")
            goals = array("H")
            assists = array("H")
            avgr = array("h")
            avgr_ok = bytearray()
            for su, (c, a, g, ast, ar) in stats_by_save_uid.items():
                suids.append(int(su))
                caps.append(max(0, min(65535, int(c))))
                apps.append(max(0, min(65535, int(a))))
                goals.append(max(0, min(65535, int(g))))
                assists.append(max(0, min(65535, int(ast))))
                if ar is None:
                    avgr.append(0)
                    avgr_ok.append(0)
                else:
                    avgr.append(max(-32767, min(32767, int(round(float(ar) * 100.0)))))
                    avgr_ok.append(1)
            _rlib().fm_cs_update_season_stats(
                ctypes.c_void_p(h),
                _ptr_of(suids), _ptr_of(caps), _ptr_of(apps), _ptr_of(goals),
                _ptr_of(assists), _ptr_of(avgr), bytes(avgr_ok), len(suids),
            )
            if hasattr(self, "_club_squad_agg_cache"):
                self._club_squad_agg_cache.clear()
            self.meta["stats_ready"] = "1"

    # ------------------------------------------------------------------
    # Native Rust Parallel Full Season-Stats & Zero-Dict Analytics (ABI v2)
    # ------------------------------------------------------------------

    def attach_stats_frame(
        self,
        body: bytes,
        layout_blob: bytes,
        pidx_arr: array,
        uid_arr: array,
    ) -> int:
        """Decode raw FM27 SPAN_REGION season-stats frame in parallel Rust & compress inside FmStore."""
        if not isinstance(body, (bytes, bytearray)) or not isinstance(layout_blob, (bytes, bytearray)):
            raise TypeError("attach_stats_frame requires bytes body and layout_blob")
        if pidx_arr.typecode != "I" or pidx_arr.itemsize != 4 or uid_arr.typecode != "q" or uid_arr.itemsize != 8:
            raise TypeError("attach_stats_frame requires array('I') pidxs and array('q') uids")
        with self._handle_lock:
            if not self._handle or not body or not layout_blob or len(pidx_arr) == 0:
                return 0
            rc = int(_rlib().fm_cs_attach_stats_frame(
                ctypes.c_void_p(self._handle),
                bytes(body), len(body),
                bytes(layout_blob), len(layout_blob),
                _ptr_of(pidx_arr), _ptr_of(uid_arr), min(len(pidx_arr), len(uid_arr)),
            ))
            return rc

    def attach_stats_raw(self, uids_arr: array, fields_arr: array, rating_scale: int = 10) -> int:
        """Compress 56-field raw u16 season stats matrix into FmStore (Python fallback path)."""
        if uids_arr.typecode != "q" or fields_arr.typecode != "H":
            raise TypeError("attach_stats_raw requires array('q') uids and array('H') fields")
        if len(fields_arr) < len(uids_arr) * len(RAW_STATS_FIELDS):
            raise ValueError("attach_stats_raw fields_arr shorter than len(uids_arr) * 56")
        with self._handle_lock:
            if not self._handle:
                return 0
            if len(uids_arr) == 0:
                # Attach a single non-matching sentinel UID so Rust drops any previously attached season matrix cleanly
                z_u = array("q", [0])
                z_f = array("H", [0] * len(RAW_STATS_FIELDS))
                rc = int(_rlib().fm_cs_attach_stats_raw(
                    ctypes.c_void_p(self._handle),
                    _ptr_of(z_u), _ptr_of(z_f), 1, max(1, int(rating_scale)),
                ))
                return rc
            rc = int(_rlib().fm_cs_attach_stats_raw(
                ctypes.c_void_p(self._handle),
                _ptr_of(uids_arr), _ptr_of(fields_arr), len(uids_arr), max(1, int(rating_scale)),
            ))
            return rc

    def stats_meta(self) -> tuple[bool, int, int]:
        """Return (has_match_stats, active_player_count, compressed_bytes)."""
        with self._handle_lock:
            if not self._handle:
                return False, 0, 0
            act = ctypes.c_uint32(0)
            mem = ctypes.c_uint64(0)
            has = bool(_rlib().fm_cs_stats_meta(
                ctypes.c_void_p(self._handle), ctypes.byref(act), ctypes.byref(mem)
            ))
            return has, int(act.value), int(mem.value)

    def release_stats_cache(self) -> None:
        """Drop ephemeral Rust StatsSoaCache immediately (0 bytes idle RAM!)."""
        with self._handle_lock:
            if self._handle:
                _rlib().fm_cs_stats_release_cache(ctypes.c_void_p(self._handle))

    @staticmethod
    def _sl_u32_arr(shortlist_uids: Iterable[int] | None) -> tuple[array | None, ctypes.c_void_p | None, int]:
        if not shortlist_uids:
            return None, None, 0
        arr = array("I", (int(u) for u in shortlist_uids if 0 <= int(u) <= 0xFFFFFFFF))
        if not arr:
            return None, None, 0
        return arr, _ptr_of(arr), len(arr)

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
        """Parallel Rust filter + sort + exact percentiles -> flat binary buffer for zero-dict QAbstractTableModel."""
        with self._handle_lock:
            if not self._handle:
                return b""
            sl_arr, sl_ptr, sl_len = self._sl_u32_arr(shortlist_uids)
            has_al = 1 if allowed_uids is not None else 0
            al_arr, al_ptr, al_len = self._sl_u32_arr(allowed_uids) if has_al else (None, None, 0)
            qb = (query or "").encode("utf-8")
            sids_b = bytes(int(s) if 0 <= int(s) < 89 else 255 for s in stat_ids)
            sort_flags = (1 if sort_desc else 0) | (2 if sort_by_pct else 0)
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            if has_al:
                rc = int(_rlib().fm_cs_stats_query_table_ex(
                    ctypes.c_void_p(self._handle),
                    max(0, int(min_mins)),
                    sl_ptr, sl_len, 1 if shortlist_only else 0,
                    int(pos_mask_filter) & 0xFFFF,
                    qb, len(qb),
                    sids_b, len(sids_b),
                    int(sort_col), sort_flags, 1 if vs_same_pos else 0,
                    1, al_ptr, al_len,
                    ctypes.byref(p), ctypes.byref(ln),
                ))
            else:
                rc = int(_rlib().fm_cs_stats_query_table(
                    ctypes.c_void_p(self._handle),
                    max(0, int(min_mins)),
                    sl_ptr, sl_len, 1 if shortlist_only else 0,
                    int(pos_mask_filter) & 0xFFFF,
                    qb, len(qb),
                    sids_b, len(sids_b),
                    int(sort_col), sort_flags, 1 if vs_same_pos else 0,
                    ctypes.byref(p), ctypes.byref(ln),
                ))
            del sl_arr, al_arr
            return _take_rust_bytes(p, int(ln.value)) if rc == 0 else b""

    def stats_scatter(
        self,
        *,
        min_mins: int = 270,
        shortlist_uids: Iterable[int] | None = None,
        shortlist_only: bool = False,
        pos_mask_filter: int = 0,
        query: str = "",
        x_stat: int = 13,
        y_stat: int = 25,
        xmin: float | None = None,
        xmax: float | None = None,
        ymin: float | None = None,
        ymax: float | None = None,
        allowed_uids: Iterable[int] | None = None,
    ) -> bytes:
        """Parallel Rust scatter projection + bounds + mean crosshairs + Pareto outlier labels -> flat binary buffer."""
        with self._handle_lock:
            if not self._handle:
                return b""
            sl_arr, sl_ptr, sl_len = self._sl_u32_arr(shortlist_uids)
            has_al = 1 if allowed_uids is not None else 0
            al_arr, al_ptr, al_len = self._sl_u32_arr(allowed_uids) if has_al else (None, None, 0)
            qb = (query or "").encode("utf-8")
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            if has_al:
                rc = int(_rlib().fm_cs_stats_scatter_ex(
                    ctypes.c_void_p(self._handle),
                    max(0, int(min_mins)),
                    sl_ptr, sl_len, 1 if shortlist_only else 0,
                    int(pos_mask_filter) & 0xFFFF,
                    qb, len(qb),
                    int(x_stat) if 0 <= int(x_stat) < 89 else 255,
                    int(y_stat) if 0 <= int(y_stat) < 89 else 255,
                    1 if xmin is not None else 0, float(xmin or 0.0),
                    1 if xmax is not None else 0, float(xmax or 0.0),
                    1 if ymin is not None else 0, float(ymin or 0.0),
                    1 if ymax is not None else 0, float(ymax or 0.0),
                    1, al_ptr, al_len,
                    ctypes.byref(p), ctypes.byref(ln),
                ))
            else:
                rc = int(_rlib().fm_cs_stats_scatter(
                    ctypes.c_void_p(self._handle),
                    max(0, int(min_mins)),
                    sl_ptr, sl_len, 1 if shortlist_only else 0,
                    int(pos_mask_filter) & 0xFFFF,
                    qb, len(qb),
                    int(x_stat) if 0 <= int(x_stat) < 89 else 255,
                    int(y_stat) if 0 <= int(y_stat) < 89 else 255,
                    1 if xmin is not None else 0, float(xmin or 0.0),
                    1 if xmax is not None else 0, float(xmax or 0.0),
                    1 if ymin is not None else 0, float(ymin or 0.0),
                    1 if ymax is not None else 0, float(ymax or 0.0),
                    ctypes.byref(p), ctypes.byref(ln),
                ))
            del sl_arr, al_arr
            return _take_rust_bytes(p, int(ln.value)) if rc == 0 else b""

    def stats_player_brief(self, uid: int) -> dict[str, Any] | None:
        """Instant O(1) hover brief for Scatter tooltips."""
        uid_i = int(uid)
        if uid_i <= 0 or uid_i > 0xFFFFFFFF:
            return None
        with self._handle_lock:
            if not self._handle:
                return None
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            rc = int(_rlib().fm_cs_stats_player_brief(
                ctypes.c_void_p(self._handle), uid_i,
                ctypes.byref(p), ctypes.byref(ln),
            ))
            if rc != 0:
                return None
            buf = _take_rust_bytes(p, int(ln.value))
        if len(buf) < 10 or buf[0] == 0:
            return None
        age_b = buf[1]
        pos_mask, mins, nl = struct.unpack_from("<HIH", buf, 2)
        off = 10
        name = buf[off : off + nl].decode("utf-8", errors="replace")
        off += nl
        cl = struct.unpack_from("<H", buf, off)[0]
        off += 2
        club = buf[off : off + cl].decode("utf-8", errors="replace")
        return {
            "uid": uid_i,
            "name": name,
            "club": club,
            "age": None if age_b == 0xFF else int(age_b),
            "pos_mask": int(pos_mask),
            "positions": decode_pos_mask(int(pos_mask)),
            "minutes": int(mins),
        }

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
        """Parallel Rust Player Stats / Dual Compare modal analytics (< 1.5 ms, works for all 44k players)."""
        import math
        from stats_engine import (
            COHORT_ID_TO_MODE,
            POS_BUCKET_LABELS,
            PRIMARY_POS_LABELS,
            STAT_KEYS_89,
        )

        u1 = int(uid1)
        u2 = int(uid2 or 0)
        if u1 <= 0 or u1 > 0xFFFFFFFF:
            return None
        if u2 < 0 or u2 > 0xFFFFFFFF:
            u2 = 0
        with self._handle_lock:
            if not self._handle:
                return None
            sl_arr, sl_ptr, sl_len = self._sl_u32_arr(shortlist_uids)
            bids_b = bytes(int(s) for s in bench_ids if 0 <= int(s) < 89)
            rids_b = bytes(int(s) if 0 <= int(s) < 89 else 255 for s in radar_ids)
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            rc = int(_rlib().fm_cs_stats_player_modal(
                ctypes.c_void_p(self._handle),
                u1,
                u2,
                int(cohort_mode) & 0xFF,
                sl_ptr, sl_len,
                bids_b, len(bids_b),
                rids_b, len(rids_b),
                ctypes.byref(p), ctypes.byref(ln),
            ))
            del sl_arr
            if rc != 0:
                return None
            buf = _take_rust_bytes(p, int(ln.value))
        if len(buf) < 20 or buf[0] == 0:
            return None

        has_p2 = buf[1] != 0
        resolved_mode_id = buf[2]
        cohort_n, p1_bench_pct, p2_bench_pct, p1_val_pct = struct.unpack_from("<Ifff", buf, 4)
        off = 20
        unpack_89f = struct.Struct("<89f").unpack_from

        def _read_player() -> dict[str, Any]:
            nonlocal off
            p_uid, age_b, ppos, pbuk, pflags, pmask, nl = struct.unpack_from("<IBBBBHH", buf, off)
            off += 12
            name = buf[off : off + nl].decode("utf-8", errors="replace")
            off += nl
            cl = struct.unpack_from("<H", buf, off)[0]
            off += 2
            club = buf[off : off + cl].decode("utf-8", errors="replace")
            off += cl
            mvals = unpack_89f(buf, off)
            off += 89 * 4
            rec: dict[str, Any] = {
                "uid": int(p_uid),
                "name": name,
                "club": club,
                "age": None if age_b == 0xFF else int(age_b),
                "primary_pos": PRIMARY_POS_LABELS[ppos] if ppos < len(PRIMARY_POS_LABELS) else "MC",
                "pos_bucket": POS_BUCKET_LABELS[pbuk] if pbuk < len(POS_BUCKET_LABELS) else "MID",
                "pos_mask": int(pmask),
                "positions": decode_pos_mask(int(pmask)),
                "is_gk": bool(pflags & 1),
                "has_match_stats": bool(pflags & 2),
            }
            for k_name, fv in zip(STAT_KEYS_89, mvals):
                if math.isnan(fv):
                    rec[k_name] = None
                elif k_name == "age":
                    rec[k_name] = int(round(fv))
                else:
                    rec[k_name] = float(fv)
            return rec

        p1 = _read_player()
        p2 = _read_player() if has_p2 else None
        n_radar = struct.unpack_from("<H", buf, off)[0]
        off += 2
        unpack_10f = struct.Struct("<10f").unpack_from
        radar_rows: list[tuple[float | None, ...]] = []
        for _ in range(n_radar):
            row10 = unpack_10f(buf, off)
            radar_rows.append(tuple(None if math.isnan(v) else float(v) for v in row10))
            off += 40

        resolved_mode = (
            COHORT_ID_TO_MODE[resolved_mode_id]
            if resolved_mode_id < len(COHORT_ID_TO_MODE)
            else "all"
        )
        return {
            "player": p1,
            "compare": p2,
            "cohort_n": int(cohort_n),
            "resolved_mode": resolved_mode,
            "p1_bench_pct": None if math.isnan(p1_bench_pct) else float(p1_bench_pct),
            "p2_bench_pct": None if math.isnan(p2_bench_pct) else float(p2_bench_pct),
            "p1_val_pct": None if math.isnan(p1_val_pct) else float(p1_val_pct),
            "radar_rows": radar_rows,
        }

    def stats_search_compare(
        self,
        *,
        query: str = "",
        prefer_bucket: int = 2,
        shortlist_uids: Iterable[int] | None = None,
        exclude_uid: int = 0,
        limit: int = 40,
        hide_ability: bool = False,
    ) -> list[dict[str, Any]]:
        """Instant Rust diacritic-folded compare picker search (< 0.5 ms)."""
        import math

        ex_uid = int(exclude_uid)
        if ex_uid < 0 or ex_uid > 0xFFFFFFFF:
            ex_uid = 0
        with self._handle_lock:
            if not self._handle:
                return []
            sl_arr, sl_ptr, sl_len = self._sl_u32_arr(shortlist_uids)
            qb = (query or "").encode("utf-8")
            pb_flag = (int(prefer_bucket) & 0x7F) | (0x80 if hide_ability else 0)
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            rc = int(_rlib().fm_cs_stats_search_compare(
                ctypes.c_void_p(self._handle),
                qb, len(qb), pb_flag,
                sl_ptr, sl_len, ex_uid, max(1, int(limit)),
                ctypes.byref(p), ctypes.byref(ln),
            ))
            del sl_arr
            if rc != 0:
                return []
            buf = _take_rust_bytes(p, int(ln.value))
        if len(buf) < 4:
            return []
        cnt = struct.unpack_from("<I", buf, 0)[0]
        off = 4
        out: list[dict[str, Any]] = []
        hdr = struct.Struct("<IBBHIfH").unpack_from
        u16 = struct.Struct("<H").unpack_from
        for _ in range(cnt):
            uid, age_b, is_sl, pmask, mins, ar, nl = hdr(buf, off)
            off += 18
            name = buf[off : off + nl].decode("utf-8", errors="replace")
            off += nl
            cl = u16(buf, off)[0]
            off += 2
            club = buf[off : off + cl].decode("utf-8", errors="replace")
            off += cl
            out.append({
                "uid": int(uid),
                "name": name,
                "club": club,
                "age": None if age_b == 0xFF else int(age_b),
                "is_shortlisted": bool(is_sl),
                "positions": decode_pos_mask(int(pmask)),
                "minutes": int(mins),
                "avg_rating": None if math.isnan(ar) else float(ar),
            })
        return out

    # ------------------------------------------------------------------
    # Native Parallel Rust Clubs Analytics & Zero-Idle Cache
    # ------------------------------------------------------------------

    def has_clubs_meta(self) -> bool:
        with self._handle_lock:
            if not self._handle:
                return False
            return bool(_rlib().fm_cs_clubs_has_meta(ctypes.c_void_p(self._handle)))

    def set_club_colors_blob(self, blob: bytes) -> int:
        with self._handle_lock:
            self._club_colors_cache = None
            if not self._handle:
                return -1
            return int(_rlib().fm_cs_set_club_colors(
                ctypes.c_void_p(self._handle), blob, len(blob)
            ))

    def club_colors_map(self) -> tuple[dict[int, tuple[int, int]], dict[str, tuple[int, int]]]:
        """Return cached (by_club_uid, by_club_name) maps of genuine FM27 (bg_rgb, fg_rgb) 24-bit colors."""
        with self._handle_lock:
            if not self._handle:
                self._club_colors_cache = None
                return {}, {}
            cached = getattr(self, "_club_colors_cache", None)
            if cached is not None:
                return cached
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            rc = int(_rlib().fm_cs_get_club_colors(
                ctypes.c_void_p(self._handle), ctypes.byref(p), ctypes.byref(ln),
            ))
            raw = _take_rust_bytes(p, int(ln.value)) if rc == 0 else b""
            by_uid: dict[int, tuple[int, int]] = {}
            if len(raw) >= 4:
                cnt = struct.unpack_from("<I", raw, 0)[0]
                max_n = (len(raw) - 4) // 16
                n_read = min(cnt, max_n)
                unpack_cc = struct.Struct("<qII").unpack_from
                off = 4
                for _ in range(n_read):
                    cuid, bg, fg = unpack_cc(raw, off)
                    if bg != 0xFF000000:
                        by_uid[int(cuid)] = (int(bg), int(fg))
                    off += 16
            by_name: dict[str, tuple[int, int]] = {}
            names_by_uid: dict[int, str] = {}
            by_name_ok = True
            if by_uid:
                try:
                    # Lightweight column decode: read club_uid (col 36) + club string dictionary only (zero full-row hydration!)
                    cidxs, _ = self._decode_col_i64(36)
                    seen_c: set[int] = set()
                    rep_idxs: list[int] = []
                    for pi, ci in enumerate(cidxs):
                        if ci not in seen_c:
                            seen_c.add(ci)
                            rep_idxs.append(pi)
                    if rep_idxs:
                        for row in self.hydrate_rows(rep_idxs, need_full_dag=False, need_skills=False):
                            cname = str(row.get("club") or "").strip()
                            cuid = row.get("club_uid")
                            if cname and cname.lower() != "free agent" and not row.get("is_free") and cuid is not None and not isinstance(cuid, bool):
                                cuid_i = int(cuid)
                                if cuid_i >= 0:
                                    names_by_uid[cuid_i] = cname
                                    c_pair = by_uid.get(cuid_i)
                                    if c_pair is not None:
                                        by_name[cname] = c_pair
                except Exception:
                    by_name_ok = False
            res = (by_uid, by_name)
            if by_name_ok:
                self._club_colors_cache = res
                if names_by_uid:
                    self._club_names_cache = names_by_uid
            return res

    def club_names_by_uid(self) -> dict[int, str]:
        """Return cached mapping of club_uid -> club_name built lazily from representative rows."""
        with self._handle_lock:
            if not self._handle:
                self._club_names_cache = None
                return {}
            cached = getattr(self, "_club_names_cache", None)
            if cached is not None:
                return cached
            names_by_uid: dict[int, str] = {}
            try:
                cidxs, _ = self._decode_col_i64(36)
                seen_c: set[int] = set()
                rep_idxs: list[int] = []
                for pi, ci in enumerate(cidxs):
                    if ci not in seen_c:
                        seen_c.add(ci)
                        rep_idxs.append(pi)
                if rep_idxs:
                    for row in self.hydrate_rows(rep_idxs, need_full_dag=False, need_skills=False):
                        cname = str(row.get("club") or "").strip()
                        cuid = row.get("club_uid")
                        if cname and cname.lower() != "free agent" and not row.get("is_free") and cuid is not None and not isinstance(cuid, bool):
                            cuid_i = int(cuid)
                            if cuid_i >= 0:
                                names_by_uid[cuid_i] = cname
            except Exception:
                return {}
            self._club_names_cache = names_by_uid
            return names_by_uid

    def on_loan_uids(self) -> set[int]:
        """Return cached set of player UIDs currently on loan (native Rust O(N) flag scan, ~1 ms)."""
        with self._handle_lock:
            if not self._handle:
                self._on_loan_uids_cache = None
                return set()
            cached = getattr(self, "_on_loan_uids_cache", None)
            if cached is not None:
                return set(cached)
            n = self.count
            if n <= 0:
                self._on_loan_uids_cache = frozenset()
                return set()
            mask = bytearray([1]) * n
            m_ptr = (ctypes.c_uint8 * n).from_buffer(mask)
            rc = int(_rlib().fm_cs_filter_on_loan_flag(ctypes.c_void_p(self._handle), 1, m_ptr))
            if rc != 0:
                return set()
            idxs = [i for i, b in enumerate(mask) if b]
            uids = frozenset(int(u) for u in self.uids_for_indices(idxs)) if idxs else frozenset()
            self._on_loan_uids_cache = uids
            return set(uids)

    def attach_clubs_meta(self, blob: bytes) -> int:
        with self._handle_lock:
            if not self._handle:
                return -1
            if hasattr(self, "_club_squad_agg_cache"):
                self._club_squad_agg_cache.clear()
            return int(_rlib().fm_cs_clubs_attach_meta(
                ctypes.c_void_p(self._handle), blob, len(blob)
            ))

    def release_clubs_cache(self) -> None:
        with self._handle_lock:
            if hasattr(self, "_club_squad_agg_cache"):
                self._club_squad_agg_cache.clear()
            if self._handle:
                _rlib().fm_cs_clubs_release_cache(ctypes.c_void_p(self._handle))

    def clubs_query(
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
        privacy_flags: int = 0,
    ) -> bytes:
        with self._handle_lock:
            if not self._handle:
                return b""
            qb = (query or "").encode("utf-8")
            lb = (league or "").encode("utf-8")
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            rc = int(_rlib().fm_cs_clubs_query(
                ctypes.c_void_p(self._handle),
                qb, len(qb),
                int(nation_id),
                lb, len(lb),
                int(gender),
                max(0, int(min_squad)),
                1 if loaded_only else 0,
                1 if has_manager_only else 0,
                int(sort_col) & 0xFF,
                1 if sort_desc else 0,
                int(privacy_flags) & 0xFF,
                ctypes.byref(p), ctypes.byref(ln),
            ))
            return _take_rust_bytes(p, int(ln.value)) if rc == 0 else b""

    def clubs_facets(
        self,
        *,
        gender: int = 0,
        min_squad: int = 1,
    ) -> tuple[list[tuple[int, str, str, int]], list[tuple[str, int]]]:
        with self._handle_lock:
            if not self._handle:
                return [], []
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            rc = int(_rlib().fm_cs_clubs_facets(
                ctypes.c_void_p(self._handle),
                int(gender),
                max(0, int(min_squad)),
                ctypes.byref(p), ctypes.byref(ln),
            ))
            if rc != 0:
                return [], []
            buf = _take_rust_bytes(p, int(ln.value))
        if len(buf) < 4:
            return [], []
        off = 0
        n_nats = struct.unpack_from("<I", buf, off)[0]
        off += 4
        nations: list[tuple[int, str, str, int]] = []
        for _ in range(n_nats):
            if off + 10 > len(buf):
                break
            nid, cnt, nml = struct.unpack_from("<iIH", buf, off)
            off += 10
            if off + nml + 2 > len(buf):
                break
            nm = buf[off : off + nml].decode("utf-8", errors="replace")
            off += nml
            nkl = struct.unpack_from("<H", buf, off)[0]
            off += 2
            if off + nkl > len(buf):
                break
            nk = buf[off : off + nkl].decode("utf-8", errors="replace")
            off += nkl
            nations.append((int(nid), nm, nk, int(cnt)))
        if off + 4 > len(buf):
            return nations, []
        n_lgs = struct.unpack_from("<I", buf, off)[0]
        off += 4
        leagues: list[tuple[str, int]] = []
        for _ in range(n_lgs):
            if off + 6 > len(buf):
                break
            cnt, ll = struct.unpack_from("<IH", buf, off)
            off += 6
            if off + ll > len(buf):
                break
            lg = buf[off : off + ll].decode("utf-8", errors="replace")
            off += ll
            leagues.append((lg, int(cnt)))
        return nations, leagues

    def clubs_facets_rich(
        self,
        *,
        gender: int = 0,
        min_squad: int = 1,
        privacy_flags: int = 0,
    ) -> tuple[list[tuple[int, str, str, int]], list[dict[str, Any]]]:
        """Return (nations, rich_leagues) where each league carries dominant nation_key/name, avg_rep & is_loaded."""
        hide_rep = bool(int(privacy_flags) & 16)
        with self._handle_lock:
            nations, base_leagues = self.clubs_facets(gender=gender, min_squad=min_squad)
            buf = self.clubs_query(
                gender=gender,
                min_squad=min_squad,
                sort_col=10 if not hide_rep else 0,
                sort_desc=not hide_rep,
                privacy_flags=int(privacy_flags) & 0xFF,
            )
        if len(buf) < 16:
            return nations, [
                {"name": lg, "count": cnt, "nation_key": "", "nation_name": "", "avg_rep": 0.0, "is_loaded": False}
                for lg, cnt in base_leagues
            ]
        try:
            _tot, n_m, _n_ld, _pad = struct.unpack_from("<IIII", buf, 0)
            rec_sz = struct.Struct("<6q3i3I8f3hH4B2I").size
            off = 16
            if off + n_m * rec_sz > len(buf):
                raise ValueError("truncated records")
            rec_start = off
            off += n_m * rec_sz
            mv = memoryview(buf)
            arenas: list[tuple[memoryview, memoryview]] = []
            for _ in range(6):
                need_o = (n_m + 1) * 4
                if off + need_o + 4 > len(buf):
                    raise ValueError("truncated arena offsets")
                offs_mv = mv[off : off + need_o].cast("I")
                off += need_o
                slen = struct.unpack_from("<I", buf, off)[0]
                off += 4
                if off + slen > len(buf):
                    raise ValueError("truncated arena bytes")
                data_mv = mv[off : off + slen]
                off += slen
                arenas.append((offs_mv, data_mv))
            nat_nm_o, nat_nm_d = arenas[1]
            nat_ky_o, nat_ky_d = arenas[2]
            lg_o, lg_d = arenas[3]
            len_nat_nm = len(nat_nm_d)
            len_nat_ky = len(nat_ky_d)
            len_lg = len(lg_d)

            agg: dict[str, dict[str, Any]] = {}
            for r in range(int(n_m)):
                ls = int(lg_o[r]); le = int(lg_o[r + 1])
                if ls < 0 or le < ls or le > len_lg:
                    raise ValueError("out-of-bounds league arena slice")
                if le == ls:
                    continue
                lg_name = bytes(lg_d[ls:le]).decode("utf-8", errors="replace")
                if not lg_name.strip():
                    continue
                # Extract reputation (offset 48, i32) and flags (offset 115, u8) directly without full tuple unpack
                ro = rec_start + r * rec_sz
                rep = 0 if hide_rep else struct.unpack_from("<i", buf, ro + 48)[0]
                flags = buf[ro + 115]
                nks = int(nat_ky_o[r]); nke = int(nat_ky_o[r + 1])
                if nks < 0 or nke < nks or nke > len_nat_ky:
                    raise ValueError("out-of-bounds nation_key arena slice")
                nk = bytes(nat_ky_d[nks:nke]).decode("utf-8", errors="replace").strip() if nke > nks else ""
                nms = int(nat_nm_o[r]); nme = int(nat_nm_o[r + 1])
                if nms < 0 or nme < nms or nme > len_nat_nm:
                    raise ValueError("out-of-bounds nation_name arena slice")
                nm = bytes(nat_nm_d[nms:nme]).decode("utf-8", errors="replace").strip() if nme > nms else ""
                entry = agg.get(lg_name)
                if entry is None:
                    entry = {"name": lg_name, "count": 0, "rep_sum": 0.0, "rep_n": 0, "is_loaded": False, "nats": {}}
                    agg[lg_name] = entry
                entry["count"] += 1
                if (not hide_rep) and rep > 0:
                    entry["rep_sum"] += float(rep)
                    entry["rep_n"] += 1
                if flags & 2:
                    entry["is_loaded"] = True
                if nk and nk.upper() != "XX":
                    pair_k = (nk, nm)
                    entry["nats"][pair_k] = entry["nats"].get(pair_k, 0) + 1

            rich_out: list[dict[str, Any]] = []
            for e in agg.values():
                nk_best, nm_best = ("", "")
                if e["nats"]:
                    (nk_best, nm_best), _ = max(e["nats"].items(), key=lambda kv: kv[1])
                avg_rep = 0.0 if hide_rep else ((e["rep_sum"] / e["rep_n"]) if e["rep_n"] > 0 else 0.0)
                rich_out.append({
                    "name": e["name"],
                    "count": int(e["count"]),
                    "nation_key": nk_best,
                    "nation_name": nm_best,
                    "avg_rep": round(avg_rep, 1),
                    "is_loaded": bool(e["is_loaded"]),
                })
            if hide_rep:
                rich_out.sort(key=lambda d: (-d["count"], d["name"].lower()))
            else:
                rich_out.sort(key=lambda d: (-d["avg_rep"], -d["count"], d["name"].lower()))
            return nations, rich_out
        except Exception:
            return nations, [
                {"name": lg, "count": cnt, "nation_key": "", "nation_name": "", "avg_rep": 0.0, "is_loaded": False}
                for lg, cnt in base_leagues
            ]

    def club_squad_aggregates(
        self,
        *,
        gender: int = 0,
        ref_date_iso: str = "",
        gap_aware: bool = False,
    ) -> dict[int, dict[str, Any]]:
        """Fast (~20 ms) columnar single-pass per-club squad aggregates cached per (gender, ref_date, gap_aware)."""
        with self._handle_lock:
            if not self._handle or self.count <= 0:
                return {}
            cache_k = (int(gender), str(ref_date_iso or ""), bool(gap_aware))
            cached = self._club_squad_agg_cache.get(cache_k)
            if cached is not None:
                return cached
            try:
                cidxs, _ = self._decode_col_i64(36)
                flags, _ = self._decode_col_i64(35)
                ages, age_none = self._decode_col_i64(2)
                cas, ca_none = self._decode_col_i64(3)
                pas, pa_none = self._decode_col_i64(4)
                cends, _ = self._decode_col_i64(10)
                heights, _ = self._decode_col_i64(11)
                caps, _ = self._decode_col_i64(14)
                assists, _ = self._decode_col_i64(17)
                reps, rep_none = self._decode_col_i64(19)
                devs, dev_none = self._decode_col_i64(25 if gap_aware else 24)

                # Resolve club_idx -> club_uid once via representative non-free player hydration (~2 ms)
                rep_pi_by_ci: dict[int, int] = {}
                for pi, ci in enumerate(cidxs):
                    if int(flags[pi]) & _FLAG_IS_FREE:
                        continue
                    if ci not in rep_pi_by_ci:
                        rep_pi_by_ci[ci] = pi
                ci_to_cuid: dict[int, int] = {}
                if rep_pi_by_ci:
                    rep_list = list(rep_pi_by_ci.values())
                    for pi_r, row in zip(rep_list, self.hydrate_rows(rep_list, need_full_dag=False, need_skills=False)):
                        cuid_v = row.get("club_uid")
                        if not row.get("is_free") and cuid_v is not None and not isinstance(cuid_v, bool):
                            cuid_i = int(cuid_v)
                            if cuid_i >= 0:
                                ci_to_cuid[int(cidxs[pi_r])] = cuid_i

                # Always align gender filtering with Rust clubs.rs (club-level gender even when clubs meta is absent!)
                allowed_club_uids: set[int] | None = None
                if gender in (0, 1):
                    cbuf = self.clubs_query(gender=gender, min_squad=1, sort_col=0, sort_desc=False, privacy_flags=0)
                    if len(cbuf) >= 16:
                        _ctot, cn_m, _cld, _cpad = struct.unpack_from("<IIII", cbuf, 0)
                        rec_sz = struct.Struct("<6q3i3I8f3hH4B2I").size
                        if 16 + cn_m * rec_sz <= len(cbuf):
                            allowed_club_uids = {
                                int(struct.unpack_from("<q", cbuf, 16 + r * rec_sz)[0])
                                for r in range(int(cn_m))
                            }

                ref_u16 = _enc_iso_date_u16(ref_date_iso)
                exp_hi = (ref_u16 + 365) if ref_u16 > 0 else 0

                # Accumulators per club_uid:
                # [max_ca, max_pa, dev_sum, dev_n, ht_sum, ht_n, loaned_in, exp12, u21, tot_ast, tot_caps, rep_sum, rep_n]
                acc: dict[int, list[int]] = {}
                n = self.count
                for i in range(n):
                    fl = int(flags[i])
                    if fl & _FLAG_IS_FREE:
                        continue
                    cuid = ci_to_cuid.get(int(cidxs[i]))
                    if cuid is None:
                        continue
                    if allowed_club_uids is not None:
                        if cuid not in allowed_club_uids:
                            continue
                    else:
                        g_enc = (fl >> _FLAG_GENDER_SHIFT) & 3
                        if gender == 0 and g_enc == 2:
                            continue
                        if gender == 1 and g_enc != 2:
                            continue
                    st = acc.get(cuid)
                    if st is None:
                        st = [-1, -1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
                        acc[cuid] = st
                    ca_v = int(cas[i])
                    if ca_v != ca_none and ca_v > 0 and ca_v > st[0]:
                        st[0] = ca_v
                    pa_v = int(pas[i])
                    if pa_v != pa_none and pa_v >= 0 and pa_v > st[1]:
                        st[1] = pa_v
                    dv = int(devs[i])
                    if dv != dev_none:
                        st[2] += dv
                        st[3] += 1
                    hv = int(heights[i])
                    if hv > 0:
                        st[4] += hv
                        st[5] += 1
                    if fl & _FLAG_ON_LOAN:
                        st[6] += 1
                    if exp_hi > 0:
                        cv = int(cends[i])
                        if ref_u16 <= cv <= exp_hi:
                            st[7] += 1
                    ag_v = int(ages[i])
                    if ag_v != age_none and 0 < ag_v <= 21:
                        st[8] += 1
                    st[9] += int(assists[i])
                    st[10] += int(caps[i])
                    rv = int(reps[i])
                    if rv != rep_none and rv >= 0:
                        st[11] += rv
                        st[12] += 1

                out: dict[int, dict[str, Any]] = {}
                for cuid, st in acc.items():
                    d: dict[str, Any] = {
                        "loaned_in": st[6],
                        "u21_count": st[8],
                        "total_assists": st[9],
                        "total_caps": st[10],
                    }
                    if exp_hi > 0:
                        d["expiring_12m"] = st[7]
                    if st[0] > 0:
                        d["max_ca"] = st[0]
                    if st[1] >= 0:
                        d["max_pa"] = st[1]
                    if st[3] > 0:
                        d["avg_dev_pct"] = round((st[2] / st[3]) * 0.01, 1)
                    if st[5] > 0:
                        d["avg_height"] = round(st[4] / st[5], 1)
                    if st[12] > 0:
                        d["avg_player_rep"] = round(st[11] / st[12], 0)
                    out[cuid] = d
                if len(self._club_squad_agg_cache) >= 4:
                    self._club_squad_agg_cache.clear()
                self._club_squad_agg_cache[cache_k] = out
                return out
            except Exception:
                return {}

    # ------------------------------------------------------------------
    # Selective native Rust row hydration (ONLY requested rows!)
    # ------------------------------------------------------------------

    def _unpack_hydrated_buf(self, buf: bytes) -> list[dict[str, Any]]:
        if len(buf) < 4:
            return []
        m = struct.unpack_from("<I", buf, 0)[0]
        off = 4
        min_pos = self._min_pos_rating
        out: list[dict[str, Any]] = []
        hdr_unpack = _ROW_HDR_STRUCT.unpack_from
        u16_unpack = struct.Struct("<H").unpack_from

        def _read_str() -> str:
            nonlocal off
            sl = u16_unpack(buf, off)[0]
            off += 2
            s = buf[off : off + sl].decode("utf-8", errors="replace")
            off += sl
            return s

        for _ in range(m):
            hdr = hdr_unpack(buf, off)
            off += _ROW_HDR_SIZE
            (
                row_id, uid, save_uid, cuid_raw, lp_raw, val_v, rcn_raw, w_wk,
                crep_raw, rc_raw, rh_raw, rw_raw,
                bdate_u16, cend_u16, height_v, caps_v, apps_v, goals_v, assists_v, ca_v,
                avgr_raw, pa_v, pc_raw, dp_raw, gdp_raw, pca_raw,
                bip_s, boop_s, pip_s, poop_s, rb_raw,
                fl, ag_b, lf_v, rf_v, av_bytes, pt_bytes,
                *pers_vals,
            ) = hdr

            name = _read_str()
            cname = _read_str() or "Free Agent"
            nat_s = _read_str()
            hgn_s = _read_str()
            hgc_s = _read_str()
            rci_s = _read_str()
            sq_s = _read_str()
            bip_r = _read_str()
            boop_r = _read_str()
            pip_r = _read_str()
            poop_r = _read_str()

            has_sk = buf[off]
            off += 1
            if has_sk:
                sk_len = buf[off]
                off += 1
                sk_bytes: bytes | None = buf[off : off + sk_len]
                off += sk_len
            else:
                sk_bytes = None

            age_v = None if ag_b == 0xFF else ag_b
            gen_enc = (fl >> _FLAG_GENDER_SHIFT) & 3
            gender_v = 0 if gen_enc == 1 else (1 if gen_enc == 2 else -1)
            nf_s, nc_s, nk_s, ns_s = _nation_meta_for_raw(nat_s)
            pmask = 0
            for k in range(14):
                if pt_bytes[k] >= min_pos:
                    pmask |= 1 << k
            pos_str = decode_pos_mask(pmask)
            igk_v = 1 if (pmask == 1 or (pmask == 0 and pt_bytes[0] >= 15)) else 0

            dev_blob = _PACK_DEV_14H(
                ca_v, pa_v, pc_raw, -1 if age_v is None else age_v,
                1 if (fl & _FLAG_PERS_KNOWN) else 0,
                pers_vals[0], pers_vals[1], pers_vals[2], pers_vals[3],
                pers_vals[4], pers_vals[5], pers_vals[6], pers_vals[7], pers_vals[8],
            )
            bips_v = None if bip_s == _SCORE_NONE else round(bip_s * 0.1, 1)
            boops_v = None if boop_s == _SCORE_NONE else round(boop_s * 0.1, 1)
            pips_v = None if pip_s == _SCORE_NONE else round(pip_s * 0.1, 1)
            poops_v = None if poop_s == _SCORE_NONE else round(poop_s * 0.1, 1)

            row_dict: dict[str, Any] = {
                "row_id": row_id,
                "uid": uid,
                "save_uid": save_uid,
                "name": name,
                "name_l": name.lower(),
                "age": age_v,
                "birth_date": _dec_iso_date_u16(bdate_u16),
                "club": cname,
                "club_l": cname.lower(),
                "club_uid": None if cuid_raw == _INT64_NONE else cuid_raw,
                "is_free": 1 if (fl & _FLAG_IS_FREE) else 0,
                "gender": gender_v,
                "nation_flags": nf_s,
                "nation_code": nc_s,
                "nation_keys": nk_s,
                "nation_search": ns_s,
                "nation_ids": nat_s,
                "hg_nation_ids": hgn_s,
                "hg_club_uids": hgc_s,
                "height_num": height_v,
                "left_foot": lf_v,
                "right_foot": rf_v,
                "on_loan": 1 if (fl & _FLAG_ON_LOAN) else 0,
                "loan_parent_club_uid": None if lp_raw == _INT64_NONE else lp_raw,
                "value_num": val_v,
                "release_clause_num": None if (fl & _FLAG_RC_NONE) else rcn_raw,
                "release_clause_info": rci_s,
                "wage_wk_num": w_wk,
                "wage_yr_num": w_wk * 52,
                "contract_end_str": _dec_iso_date_u16(cend_u16),
                "squad_status": sq_s,
                "caps": caps_v,
                "apps": apps_v,
                "goals": goals_v,
                "assists": assists_v,
                "avg_rating": None if (fl & _FLAG_AVGR_NONE) else round(avgr_raw * 0.01, 2),
                "ca": ca_v,
                "pa": pa_v,
                "gap": max(0, pa_v - ca_v),
                "dev_pct": None if dp_raw == _DEV_NONE else round(dp_raw * 0.01, 2),
                "ga_dev_pct": None if gdp_raw == _DEV_NONE else round(gdp_raw * 0.01, 2),
                "proj_ca": None if pca_raw == _DEV_NONE else round(pca_raw * 0.01, 2),
                "rep_current": None if rc_raw == _INT32_NONE else rc_raw,
                "rep_home": None if rh_raw == _INT32_NONE else rh_raw,
                "rep_world": None if rw_raw == _INT32_NONE else rw_raw,
                "rep_bucket": None if rb_raw == _INT16_NONE else rb_raw,
                "club_reputation": None if crep_raw == _INT32_NONE else crep_raw,
                "best_ip_role": bip_r if bips_v is not None else None,
                "best_ip_score": bips_v,
                "best_oop_role": boop_r if boops_v is not None else None,
                "best_oop_score": boops_v,
                "pure_ip_role": pip_r if pips_v is not None else None,
                "pure_ip_score": pips_v,
                "pure_oop_role": poop_r if poops_v is not None else None,
                "pure_oop_score": poops_v,
                "positions": pos_str,
                "is_gk": igk_v,
                "pace": av_bytes[_IDX_PACE],
                "acc": av_bytes[_IDX_ACC],
                "sta": av_bytes[_IDX_STA],
                "jmp": av_bytes[_IDX_JMP],
                "attr_vec": av_bytes,
                "pos_tuple": pt_bytes,
                "dev_inputs": dev_blob,
                "skill_ids": sk_bytes,
            }
            for pi, pname in enumerate(_PERS_COLS):
                row_dict[pname] = pers_vals[pi]
            out.append(row_dict)
        return out

    def hydrate_rows(
        self,
        indices: Sequence[int],
        *,
        _pre_handle: int = 0,
        need_full_dag: bool = True,
        need_skills: bool = True,
    ) -> list[dict[str, Any]]:
        with self._handle_lock:
            if not self._handle:
                return []
            idxs = array("I", (int(i) for i in indices if 0 <= int(i) < self.count))
            if not idxs:
                return []
            p = ctypes.c_void_p()
            ln = ctypes.c_size_t()
            rc = _rlib().fm_cs_hydrate_rows_ex(
                ctypes.c_void_p(self._handle),
                ctypes.c_void_p(_pre_handle) if _pre_handle else None,
                _ptr_of(idxs), len(idxs),
                1 if need_full_dag else 0,
                1 if need_skills else 0,
                ctypes.byref(p), ctypes.byref(ln),
            )
            if rc != 0:
                return []
            buf = _take_rust_bytes(p, int(ln.value))
        return self._unpack_hydrated_buf(buf)

    def get_row_by_uid(self, uid: int, *, light: bool = False) -> dict[str, Any] | None:
        with self._handle_lock:
            if not self._handle:
                return None
            idx = int(_rlib().fm_cs_find_uid(ctypes.c_void_p(self._handle), int(uid)))
            if idx < 0:
                return None
            if light:
                rows = self.hydrate_rows([idx], need_full_dag=False, need_skills=False)
            else:
                rows = self.hydrate_rows([idx])
            return rows[0] if rows else None

    def _unpack_hydrated_tuples(self, buf: bytes) -> list[tuple[Any, ...]]:
        """Fast zero-dict binary unpack directly into _SAVE_DB_INSERT_COLS tuple order for SQLite export."""
        if len(buf) < 4:
            return []
        (m,) = struct.unpack_from("<I", buf, 0)
        if m == 0:
            return []
        off = 4
        min_pos = self._min_pos_rating
        out: list[tuple[Any, ...]] = []
        hdr_unpack = _ROW_HDR_STRUCT.unpack_from
        u16_unpack = struct.Struct("<H").unpack_from
        pack_dev = _PACK_DEV_14H
        dec_date = _dec_iso_date_u16
        nat_meta = _nation_meta_for_raw
        dec_pos = decode_pos_mask
        idx_pace, idx_acc, idx_sta, idx_jmp = _IDX_PACE, _IDX_ACC, _IDX_STA, _IDX_JMP

        for _ in range(m):
            (
                _row_id, uid, save_uid, cuid_raw, lp_raw, val_v, rcn_raw, w_wk,
                crep_raw, rc_raw, rh_raw, rw_raw,
                bdate_u16, cend_u16, height_v, caps_v, apps_v, goals_v, assists_v, ca_v,
                avgr_raw, pa_v, pc_raw, dp_raw, gdp_raw, pca_raw,
                bip_s, boop_s, pip_s, poop_s, rb_raw,
                fl, ag_b, lf_v, rf_v, av_bytes, pt_bytes,
                p0, p1, p2, p3, p4, p5, p6, p7, p8, p9, p10, p11, p12, p13, p14, p15,
            ) = hdr_unpack(buf, off)
            off += _ROW_HDR_SIZE

            sl = u16_unpack(buf, off)[0]; off += 2; name = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; cname = buf[off:off + sl].decode("utf-8", errors="replace") or "Free Agent"; off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; nat_s = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; hgn_s = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; hgc_s = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; rci_s = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; sq_s = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; bip_r = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; boop_r = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; pip_r = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl
            sl = u16_unpack(buf, off)[0]; off += 2; poop_r = buf[off:off + sl].decode("utf-8", errors="replace"); off += sl

            has_sk = buf[off]; off += 1
            if has_sk:
                sk_len = buf[off]; off += 1
                sk_bytes: bytes | None = buf[off:off + sk_len]; off += sk_len
            else:
                sk_bytes = None

            age_v = None if ag_b == 0xFF else ag_b
            gen_enc = (fl >> _FLAG_GENDER_SHIFT) & 3
            gender_v = 0 if gen_enc == 1 else (1 if gen_enc == 2 else -1)
            nf_s, nc_s, nk_s, ns_s = nat_meta(nat_s)
            pmask = 0
            for k in range(14):
                if pt_bytes[k] >= min_pos:
                    pmask |= 1 << k
            pos_str = dec_pos(pmask)
            igk_v = 1 if (pmask == 1 or (pmask == 0 and pt_bytes[0] >= 15)) else 0
            dev_blob = pack_dev(
                ca_v, pa_v, pc_raw, -1 if age_v is None else age_v,
                1 if (fl & _FLAG_PERS_KNOWN) else 0,
                p0, p1, p2, p3, p4, p5, p6, p7, p8,
            )
            bips_v = None if bip_s == _SCORE_NONE else round(bip_s * 0.1, 1)
            boops_v = None if boop_s == _SCORE_NONE else round(boop_s * 0.1, 1)
            pips_v = None if pip_s == _SCORE_NONE else round(pip_s * 0.1, 1)
            poops_v = None if poop_s == _SCORE_NONE else round(poop_s * 0.1, 1)

            out.append((
                uid, save_uid, name, name.lower(), age_v, dec_date(bdate_u16),
                cname, cname.lower(), None if cuid_raw == _INT64_NONE else cuid_raw,
                1 if (fl & _FLAG_IS_FREE) else 0, gender_v,
                nf_s, nc_s, nk_s, ns_s, nat_s, hgn_s, hgc_s,
                height_v, lf_v, rf_v, 1 if (fl & _FLAG_ON_LOAN) else 0,
                None if lp_raw == _INT64_NONE else lp_raw,
                val_v, None if (fl & _FLAG_RC_NONE) else rcn_raw, rci_s, w_wk, w_wk * 52,
                dec_date(cend_u16), sq_s, caps_v, apps_v, goals_v, assists_v,
                None if (fl & _FLAG_AVGR_NONE) else round(avgr_raw * 0.01, 2),
                ca_v, pa_v, max(0, pa_v - ca_v),
                None if dp_raw == _DEV_NONE else round(dp_raw * 0.01, 2),
                None if gdp_raw == _DEV_NONE else round(gdp_raw * 0.01, 2),
                None if pca_raw == _DEV_NONE else round(pca_raw * 0.01, 2),
                p0, p1, p2, p3, p4, p5, p6, p7, p8, p9, p10, p11, p12, p13, p14, p15,
                None if rc_raw == _INT32_NONE else rc_raw,
                None if rh_raw == _INT32_NONE else rh_raw,
                None if rw_raw == _INT32_NONE else rw_raw,
                None if rb_raw == _INT16_NONE else rb_raw,
                None if crep_raw == _INT32_NONE else crep_raw,
                bip_r if bips_v is not None else None, bips_v,
                boop_r if boops_v is not None else None, boops_v,
                pip_r if pips_v is not None else None, pips_v,
                poop_r if poops_v is not None else None, poops_v,
                pos_str, igk_v,
                av_bytes[idx_pace], av_bytes[idx_acc], av_bytes[idx_sta], av_bytes[idx_jmp],
                av_bytes, pt_bytes, dev_blob, sk_bytes,
            ))
        return out

    def export_sqlite(self, dest_path: Path, config: dict[str, Any] | None = None) -> Path:
        with self._handle_lock:
            h = self._require_handle()
            if config is not None:
                engine = _si.build_engine(config["dwrs"])
                self.prepare_and_fill_groups(set(_si._GROUP_COLUMNS), config, engine)
            dest = Path(dest_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            lib = _rlib()
            with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".export-", suffix=".db", delete=False) as tf:
                staging = Path(tf.name)
            pre_h = int(lib.fm_cs_predecode_begin(ctypes.c_void_p(h)) or 0)
            try:
                with closing(sqlite3.connect(staging)) as conn:
                    conn.execute("PRAGMA page_size = 8192")
                    conn.execute("PRAGMA cache_size = -16384")
                    conn.execute("PRAGMA temp_store = MEMORY")
                    conn.execute("PRAGMA journal_mode = OFF")
                    conn.execute("PRAGMA synchronous = OFF")
                    conn.executescript(_si._SAVE_DB_SCHEMA)
                    insert_sql = f"INSERT INTO players ({_si._SAVE_DB_INSERT_COLS}) VALUES ({_si._SAVE_DB_INSERT_PH})"
                    chunk = 8192
                    p = ctypes.c_void_p()
                    ln = ctypes.c_size_t()
                    h_ptr = ctypes.c_void_p(h)
                    pre_ptr = ctypes.c_void_p(pre_h) if pre_h else None
                    for start in range(0, self.count, chunk):
                        end = min(self.count, start + chunk)
                        idxs = array("I", range(start, end))
                        rc = lib.fm_cs_hydrate_rows(h_ptr, pre_ptr, _ptr_of(idxs), len(idxs), ctypes.byref(p), ctypes.byref(ln))
                        if rc != 0:
                            raise RuntimeError(f"Hydrate failed during export_sqlite (rc={rc})")
                        rows_t = self._unpack_hydrated_tuples(_take_rust_bytes(p, int(ln.value)))
                        conn.executemany(insert_sql, rows_t)
                        del rows_t
                    for idx_sql in _si._SAVE_DB_INDEXES:
                        conn.execute(idx_sql)
                    export_meta = dict(self.meta)
                    if config is not None:
                        export_meta.update(_si._cache_signatures(config))
                    try:
                        cp = ctypes.c_void_p()
                        cln = ctypes.c_size_t()
                        if int(lib.fm_cs_get_club_colors(h_ptr, ctypes.byref(cp), ctypes.byref(cln))) == 0:
                            cc_raw = _take_rust_bytes(cp, int(cln.value))
                            if len(cc_raw) > 4:
                                export_meta["_club_colors_zlib_b64"] = base64.b64encode(
                                    zlib.compress(cc_raw, level=6)
                                ).decode("ascii")
                    except Exception:
                        pass
                    conn.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", export_meta.items())
                    conn.commit()
                staging.replace(dest)
                return dest
            finally:
                if pre_h:
                    lib.fm_cs_predecode_end(ctypes.c_void_p(pre_h))
                staging.unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # Native Rust filtering + bounded top-K sorting (zero pymalloc!)
    # ------------------------------------------------------------------

    def _extract_col_for_indices(
        self,
        col_key: str,
        idxs: Sequence[int],
        *,
        target_role: str | None = None,
        role_engine: DwrsEngine | None = None,
        active_role_cache: dict[str, array] | None = None,
        for_filter_role: bool = False,
        full_roles: bool = False,
    ) -> list[Any]:
        m = len(idxs)
        if m == 0:
            return []
        spec = _resolve_col_code(col_key)
        if spec is not None and col_key not in ("birth_date", "contract_end"):
            cc, sub, scale = spec
            arr, nv = self._decode_col_i64(cc, sub)
            if scale == 1.0:
                if nv is None:
                    return [arr[i] for i in idxs]
                return [None if (v := arr[i]) == nv else v for i in idxs]
            if nv is None:
                return [arr[i] * scale for i in idxs]
            ndig = 2 if abs(scale - 0.01) < 1e-9 else (1 if abs(scale - 0.1) < 1e-9 else 4)
            return [None if (v := arr[i]) == nv else round(v * scale, ndig) for i in idxs]

        if col_key == "name":
            with self._handle_lock:
                h = self._require_handle()
                ia = array("I", idxs)
                p = ctypes.c_void_p()
                ln = ctypes.c_size_t()
                _rlib().fm_cs_pick_names_nul(ctypes.c_void_p(h), _ptr_of(ia), len(ia), ctypes.byref(p), ctypes.byref(ln))
                raw = _take_rust_bytes(p, int(ln.value))
            return [s.decode("utf-8", errors="replace").lower() for s in raw.split(b"\x00")]
        if col_key == "club":
            ci, _ = self._decode_col_i64(36)
            return [s.lower() for s in _pick_from_nul(self._dec_nul("club_names"), [ci[i] for i in idxs])]
        if col_key == "nation":
            ni, _ = self._decode_col_i64(37)
            nstrs = _pick_from_nul(self._dec_nul("nation_ids"), [ni[i] for i in idxs])
            return [_nation_meta_for_raw(s)[1] for s in nstrs]
        if col_key == "birth_date":
            arr, _ = self._decode_col_i64(9)
            return [None if (v := arr[i]) == 0 else _dec_iso_date_u16(v) for i in idxs]
        if col_key == "contract_end":
            arr, _ = self._decode_col_i64(10)
            return [None if (v := arr[i]) == 0 else _dec_iso_date_u16(v) for i in idxs]
        if col_key == "squad_status":
            si, _ = self._decode_col_i64(40)
            return _pick_from_nul(self._dec_nul("squad_status"), [si[i] for i in idxs])
        if col_key == "on_loan":
            fb, _ = self._decode_col_i64(35)
            return [1 if (fb[i] & _FLAG_ON_LOAN) else 0 for i in idxs]
        if col_key == "positions":
            masks, _ = self._decode_col_i64(34)
            return [decode_pos_mask(masks[i]) for i in idxs]

        if (col_key.startswith("role:") or col_key in ("role", "target_score")) and role_engine is not None:
            rid = target_role if col_key in ("role", "target_score") else col_key[5:]
            if not rid or rid not in role_engine.role_weights:
                return [0.0] * m
            arr = active_role_cache.get(rid) if active_role_cache else None
            is_target_display = (col_key == "role")
            is_gk_role = rid in role_engine.gk_roles
            if arr is not None and len(arr) > self.count:
                if for_filter_role:
                    masks, _ = self._decode_col_i64(34)
                    zero_pos_idxs = [i for i in idxs if masks[i] == 0] if self._min_pos_rating > 15 else []
                    zero_gk_set: set[int] = set()
                    if zero_pos_idxs:
                        for zi, zr in zip(zero_pos_idxs, self.hydrate_rows(zero_pos_idxs, need_full_dag=False, need_skills=False)):
                            if zr["pos_tuple"][0] >= 15:
                                zero_gk_set.add(zi)
                    out_r: list[float | None] = [None] * m
                    for j, i in enumerate(idxs):
                        v = arr[i + 1]
                        if v < 0.0:
                            continue
                        pm = masks[i]
                        is_gk_bit = bool(pm & 1) or (pm == 0 and i in zero_gk_set)
                        igk = is_gk_bit and not bool(pm & ~1)
                        in_pool = is_gk_bit if is_gk_role else (not igk)
                        out_r[j] = round(v, 2) if (full_roles or in_pool) else v
                    return out_r
                if is_target_display:
                    return [round(round(v, 2), 1) if (v := arr[i + 1]) >= 0.0 else 0.0 for i in idxs]
                return [round(v, 2) if (v := arr[i + 1]) >= 0.0 else 0.0 for i in idxs]

            rows = self.hydrate_rows(idxs)
            if for_filter_role:
                mp = self._min_pos_rating
                out_dyn: list[float | None] = [None] * m
                for j, r in enumerate(rows):
                    pt = r["pos_tuple"]
                    val = role_engine.evaluate_vec(r["attr_vec"], rid, pt)
                    if val is None:
                        continue
                    pm = 0
                    for k in range(14):
                        if pt[k] >= mp:
                            pm |= 1 << k
                    is_gk_bit = bool(pm & 1) or (pm == 0 and pt[0] >= 15)
                    igk = is_gk_bit and not bool(pm & ~1)
                    in_pool = is_gk_bit if is_gk_role else (not igk)
                    out_dyn[j] = round(val, 2) if (full_roles or in_pool) else val
                return out_dyn
            out_s: list[float] = [0.0] * m
            for j, r in enumerate(rows):
                val = role_engine.evaluate_vec(r["attr_vec"], rid, r["pos_tuple"])
                if val is not None:
                    r2 = round(val, 2)
                    out_s[j] = round(r2, 1) if is_target_display else r2
            return out_s

        return [0] * m

    def filter_and_sort(
        self,
        *,
        scope: str,
        club_q: str,
        search_q: str,
        managed_uid: int | None,
        managed_nat_id: int | None,
        export_uids: set[int] | None,
        nation_codes_filter: set[str],
        text_filters: dict[str, str],
        position_spec_groups: list[list[tuple[int, int]]],
        num_filters: dict[str, tuple[float | None, float | None]],
        adv_filters: dict[str, Any],
        ref_date: dt.date | None,
        target_role: str | None,
        role_engine: DwrsEngine,
        active_role_cache: dict[str, array],
        sort_terms: dict[str, tuple[str, tuple[Any, ...], str | None, str | None, bool]],
        sort_dirs: dict[str, str],
        limit: int,
        offset: int,
        full_roles: bool,
        exact_club_uid: int | None = None,
        cancel: CancelToken | None = None,
    ) -> tuple[list[int], int]:
        with self._handle_lock:
            return self._filter_and_sort_locked(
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
                sort_terms=sort_terms,
                sort_dirs=sort_dirs,
                limit=limit,
                offset=offset,
                full_roles=full_roles,
                exact_club_uid=exact_club_uid,
                cancel=cancel,
            )

    def _filter_and_sort_locked(
        self,
        *,
        scope: str,
        club_q: str,
        search_q: str,
        managed_uid: int | None,
        managed_nat_id: int | None,
        export_uids: set[int] | None,
        nation_codes_filter: set[str],
        text_filters: dict[str, str],
        position_spec_groups: list[list[tuple[int, int]]],
        num_filters: dict[str, tuple[float | None, float | None]],
        adv_filters: dict[str, Any],
        ref_date: dt.date | None,
        target_role: str | None,
        role_engine: DwrsEngine,
        active_role_cache: dict[str, array],
        sort_terms: dict[str, tuple[str, tuple[Any, ...], str | None, str | None, bool]],
        sort_dirs: dict[str, str],
        limit: int,
        offset: int,
        full_roles: bool,
        exact_club_uid: int | None = None,
        cancel: CancelToken | None = None,
    ) -> tuple[list[int], int]:
        h = self._require_handle()
        n = self.count
        if n == 0:
            return [], 0
        limit = max(0, int(limit))
        offset = max(0, int(offset))

        lib = _rlib()
        mask = bytearray(b"\x01") * n
        m_ptr = _ptr_of(mask)
        h_ptr = ctypes.c_void_p(h)

        def _check_cancel() -> None:
            if cancel is not None and cancel.cancelled:
                raise InterruptedError("Query cancelled")

        # 1. Scope & exact club_uid filter (100% native Rust!)
        if exact_club_uid is not None:
            ecu = int(exact_club_uid)
            if ecu < 0 or ecu > 0x7FFFFFFFFFFFFFFF:
                return [], 0
            lib.fm_cs_filter_scope_my_club(h_ptr, ecu, m_ptr)
            cands = [i for i in range(n) if mask[i]]
            if not cands:
                return [], 0
            # Match clubs.rs strictly: current club_uid == ecu and not a free agent (excludes loaned-out players)
            for idx_p, row_chk in zip(cands, self.hydrate_rows(cands, need_full_dag=False, need_skills=False)):
                if row_chk.get("is_free") or row_chk.get("club_uid") != ecu:
                    mask[idx_p] = 0
        elif scope == "my_club":
            if managed_uid is None:
                return [], 0
            lib.fm_cs_filter_scope_my_club(h_ptr, int(managed_uid), m_ptr)
        elif scope == "club" and club_q:
            q_fold = _fold_search_text(club_q)
            good_c = _matching_nul_indices(self._dec_nul("club_names"), lambda s: q_fold in _fold_search_text(s))
            self._filter_idx_set(36, good_c, m_ptr)
        if not any(mask):
            return [], 0
        _check_cancel()

        # 2. Export UIDs whitelist (native Rust!)
        if export_uids is not None:
            if not export_uids:
                return [], 0
            ua = array("q", export_uids)
            lib.fm_cs_filter_export_uids(h_ptr, _ptr_of(ua), len(ua), m_ptr)
            del ua
            if not any(mask):
                return [], 0

        # 3 & 4. Gender + flag-gated advanced filters (ONE native Rust pass!)
        g_code = {"exclude_women": 1, "men": 2, "women": 3}.get(str(adv_filters.get("gender_mode") or "exclude_women"), 0)
        free_only = 1 if (adv_filters and adv_filters.get("free_transfer")) else 0
        rc_mode = {"has": 1, "none": 2}.get(str((adv_filters or {}).get("release_clause_mode") or ""), 0)
        loan_mode = {"exclude": 1, "only": 2}.get(str((adv_filters or {}).get("loan_mode") or ""), 0)
        foot_mode = {"left": 1, "right": 2, "both": 3, "left_dom": 4, "right_dom": 5}.get(
            str((adv_filters or {}).get("foot_mode") or ""), 0
        )
        expiry = str((adv_filters or {}).get("contract_expiry") or "")
        exp_mode = 0
        cutoff_u16 = 0
        if expiry:
            months = 0
            if "_" in expiry:
                tail = expiry.rsplit("_", 1)[-1]
                if tail.isascii() and tail.isdigit():
                    months = int(tail)
            if months > 0:
                cutoff_u16 = (
                    _enc_iso_date_u16((ref_date + dt.timedelta(days=months * 31)).isoformat())
                    if ref_date is not None
                    else 0
                )
                exp_mode = 2 if expiry.startswith("free_or_") else 1

        if g_code or free_only or rc_mode or loan_mode or foot_mode or exp_mode:
            lib.fm_cs_filter_flags_adv(
                h_ptr, g_code, free_only, rc_mode, loan_mode,
                1 if managed_uid is not None else 0, int(managed_uid or 0),
                foot_mode, exp_mode, cutoff_u16, m_ptr,
            )
            if not any(mask):
                return [], 0

        if adv_filters:
            hg_mode = adv_filters.get("hg_mode")
            if hg_mode == "club":
                if managed_uid is None:
                    return [], 0
                lib.fm_cs_filter_hg_club(h_ptr, int(managed_uid), m_ptr)
                if not any(mask):
                    return [], 0
            elif hg_mode == "domestic":
                if managed_nat_id is None:
                    return [], 0
                needle = f",{managed_nat_id},"
                good_n = _matching_nul_indices(self._dec_nul("nation_ids"), lambda s: needle in f",{s},")
                self._filter_idx_set(37, good_n, m_ptr)
                if not any(mask):
                    return [], 0
            elif hg_mode == "nation":
                if managed_nat_id is None:
                    return [], 0
                needle = f",{managed_nat_id},"
                hgn_nul = self._dec_nul("hg_nation_ids")
                good_h = array("I", _matching_nul_indices(hgn_nul, lambda s: needle in f",{s},"))
                eq_hits = _matching_nul_indices(hgn_nul, lambda s: s == "=")
                eq_idx = eq_hits[0] if eq_hits else -1
                prim_good = (
                    array("I", _matching_nul_indices(
                        self._dec_nul("nation_ids"),
                        lambda s: bool(s) and s.split(",", 1)[0] == str(managed_nat_id),
                    ))
                    if eq_idx >= 0
                    else array("I")
                )
                lib.fm_cs_filter_hg_nation(
                    h_ptr,
                    _ptr_of(good_h) if len(good_h) else None, len(good_h),
                    eq_idx,
                    _ptr_of(prim_good) if len(prim_good) else None, len(prim_good),
                    m_ptr,
                )
                if not any(mask):
                    return [], 0

            eu_mode = adv_filters.get("eu_mode")
            if eu_mode in ("eu", "eea", "non_eu"):
                region = core_analyze.EEA_CH_ISO2 if eu_mode == "eea" else core_analyze.EU_ISO2
                good_n = _matching_nul_indices(
                    self._dec_nul("nation_ids"),
                    lambda raw: any(c in region for c in _nation_meta_for_raw(raw)[2].upper().split(",") if c),
                )
                self._filter_idx_set(37, good_n, m_ptr, invert=(eu_mode == "non_eu"))
                if not any(mask):
                    return [], 0

            raw_skill_ids = adv_filters.get("skill_ids")
            if isinstance(raw_skill_ids, list) and raw_skill_ids:
                sids = bytes(
                    dict.fromkeys(
                        int(str(rs)) for rs in raw_skill_ids
                        if not isinstance(rs, bool) and str(rs).isascii() and str(rs).isdigit() and 0 <= int(str(rs)) <= 255
                    )
                )
                if sids:
                    any_m = 1 if str(adv_filters.get("skill_mode") or "").lower() == "any" else 0
                    lib.fm_cs_filter_skills(h_ptr, sids, len(sids), any_m, m_ptr)
                    if not any(mask):
                        return [], 0

        _check_cancel()

        # 5. Nation codes (native Rust!)
        if nation_codes_filter:
            good_n = _matching_nul_indices(
                self._dec_nul("nation_ids"),
                lambda raw: any(f",{nc}," in f",{_nation_meta_for_raw(raw)[2].upper()}," for nc in nation_codes_filter),
            )
            self._filter_idx_set(37, good_n, m_ptr)
            if not any(mask):
                return [], 0

        # 6. Position rating spec groups (native Rust!)
        for specs_grp in position_spec_groups:
            if not specs_grp:
                return [], 0
            pi_b = bytes(idx for idx, _ in specs_grp)
            mv_b = bytes(mv for _, mv in specs_grp)
            lib.fm_cs_filter_pos_group(h_ptr, pi_b, mv_b, len(specs_grp), m_ptr)
            if not any(mask):
                return [], 0

        # 7. Search query (native Rust!)
        if search_q:
            qb = search_q.encode("utf-8")
            u_val = 0
            has_u = 0
            if search_q.isascii() and search_q.isdigit():
                parsed_u = int(search_q)
                if 0 <= parsed_u <= 0x7FFFFFFFFFFFFFFF:
                    has_u = 1
                    u_val = parsed_u
            lib.fm_cs_filter_search(h_ptr, qb, len(qb), 1, has_u, u_val, m_ptr)
            if not any(mask):
                return [], 0

        # 8. Text column filters (native Rust!)
        for tkey, needle in text_filters.items():
            if tkey == "name":
                nb = needle.encode("utf-8")
                lib.fm_cs_filter_search(h_ptr, nb, len(nb), 0, 0, 0, m_ptr)
            elif tkey == "club":
                n_fold = _fold_search_text(needle)
                good_c = _matching_nul_indices(self._dec_nul("club_names"), lambda s: n_fold in _fold_search_text(s))
                self._filter_idx_set(36, good_c, m_ptr)
            elif tkey == "nation":
                good_n = _matching_nul_indices(self._dec_nul("nation_ids"), lambda raw: needle in _nation_meta_for_raw(raw)[3])
                self._filter_idx_set(37, good_n, m_ptr)
            elif tkey == "birth_date":
                nb = needle.encode("utf-8")
                lib.fm_cs_filter_date_text(h_ptr, 9, nb, len(nb), m_ptr)
            elif tkey == "contract_end":
                nb = needle.encode("utf-8")
                lib.fm_cs_filter_date_text(h_ptr, 10, nb, len(nb), m_ptr)
            elif tkey == "squad_status":
                good_s = _matching_nul_indices(self._dec_nul("squad_status"), lambda s: needle in s.lower())
                self._filter_idx_set(40, good_s, m_ptr)
            elif tkey == "on_loan":
                if "loan".startswith(needle) or needle in ("yes", "ye", "y", "1", "true", "on"):
                    lib.fm_cs_filter_on_loan_flag(h_ptr, 1, m_ptr)
                elif "no".startswith(needle) or needle in ("0", "false", "off", "none", "-", "—"):
                    lib.fm_cs_filter_on_loan_flag(h_ptr, 0, m_ptr)
                else:
                    return [], 0
            elif tkey == "positions":
                masks, _ = self._decode_col_i64(34)
                for i in range(n):
                    if mask[i] and needle not in decode_pos_mask(masks[i]).lower():
                        mask[i] = 0
                del masks
            if not any(mask):
                return [], 0

        _check_cancel()

        # 9. Numeric filters (native Rust fast path!)
        non_role_nums = [(k, b) for k, b in num_filters.items() if not (k.startswith("role:") or k == "target_score")]
        role_nums = [(k, b) for k, b in num_filters.items() if k.startswith("role:") or k == "target_score"]
        for nkey, (low, high) in (*non_role_nums, *role_nums):
            _check_cancel()
            if nkey == "target_score" and not target_role:
                continue
            spec = _resolve_col_code(nkey)
            if spec is not None:
                cc, sub, scale = spec
                ok = lib.fm_cs_filter_numeric(
                    h_ptr, cc, sub,
                    1 if low is not None else 0, float(low or 0.0),
                    1 if high is not None else 0, float(high or 0.0),
                    float(scale), m_ptr,
                )
                if ok:
                    if not any(mask):
                        return [], 0
                    continue
            is_role = nkey.startswith("role:") or nkey == "target_score"
            cur_list = [i for i, b in enumerate(mask) if b]
            vals = self._extract_col_for_indices(
                nkey, cur_list, target_role=target_role,
                role_engine=role_engine, active_role_cache=active_role_cache,
                for_filter_role=is_role, full_roles=full_roles,
            )
            for j, idx in enumerate(cur_list):
                v = vals[j]
                if v is None or (low is not None and v < low) or (high is not None and v > high):
                    mask[idx] = 0
            del cur_list, vals
            if not any(mask):
                return [], 0

        total_matched = mask.count(1)
        if total_matched == 0:
            return [], 0
        _check_cancel()

        # 10. Sorting — native Rust bounded top-K heap (zero pymalloc!)
        if limit > 0 and offset >= total_matched:
            return [], total_matched
        term_keys = list(sort_terms.keys())
        if not term_keys:
            surviving = [i for i, b in enumerate(mask) if b]
            return (surviving[offset : offset + limit] if limit > 0 else surviving), total_matched
        dir_vals = [sort_dirs.get(k, "DESC") for k in term_keys]
        nulls_last_keys = {
            "skill_count", "rep_current", "rep_home", "rep_world", "rep_bucket",
            "club_reputation", "release_clause", "value", "pa", "age",
            "dev_pct", "ga_dev_pct", "proj_ca", "avg_rating",
            "birth_date", "contract_end",
            "best_ip", "best_oop", "pure_ip", "pure_oop",
            "best_ip_score", "best_oop_score", "pure_ip_score", "pure_oop_score",
        }
        str_sort_cols = {"name", "club", "nation", "birth_date", "contract_end", "squad_status", "positions"}

        if len(term_keys) == 1 and limit > 0:
            tk = term_keys[0]
            spec = _resolve_col_code(tk)
            if spec is not None:
                cc, sub, _ = spec
                k_need = min(total_matched, offset + limit)
                if k_need <= 0:
                    return [], total_matched
                out_u32 = array("I", [0]) * k_need
                got = int(lib.fm_cs_topk(
                    h_ptr, cc, sub, m_ptr, k_need,
                    1 if dir_vals[0] == "DESC" else 0,
                    1 if tk in nulls_last_keys else 0,
                    _ptr_of(out_u32),
                ))
                if got >= 0:
                    return list(out_u32[offset:got]), total_matched

        surviving = [i for i, b in enumerate(mask) if b]
        use_rank_sum = len(set(dir_vals)) > 1 or (
            len(term_keys) > 1 and any(tk in str_sort_cols for tk in term_keys)
        )
        if use_rank_sum:
            rank_sum = [0] * total_matched
            for tk in term_keys:
                vals = self._extract_col_for_indices(
                    tk, surviving, target_role=target_role,
                    role_engine=role_engine, active_role_cache=active_role_cache,
                )
                desc = sort_dirs.get(tk, "DESC") == "DESC"
                non_null = [p for p in range(total_matched) if vals[p] is not None]
                nulls = [p for p in range(total_matched) if vals[p] is None]
                non_null.sort(key=lambda p: vals[p], reverse=desc)
                ordered = non_null + nulls
                prev_val = object()
                cur_rank = 1
                for r_idx, pos in enumerate(ordered):
                    v = vals[pos]
                    if r_idx == 0 or v != prev_val:
                        cur_rank = r_idx + 1
                        prev_val = v
                    rank_sum[pos] += cur_rank
                del vals
            order_pos = list(range(total_matched))
            order_pos.sort(key=lambda p: (rank_sum[p], surviving[p]))
            sorted_idxs = [surviving[p] for p in order_pos]
        elif len(term_keys) > 1:
            desc = dir_vals[0] == "DESC"
            sums = [0.0] * total_matched
            missing = [0] * total_matched
            for tk in term_keys:
                vals = self._extract_col_for_indices(
                    tk, surviving, target_role=target_role,
                    role_engine=role_engine, active_role_cache=active_role_cache,
                )
                for p, v in enumerate(vals):
                    if v is None:
                        missing[p] += 1
                    else:
                        try:
                            fv = float(v)
                            if math.isfinite(fv):
                                sums[p] += fv
                            else:
                                missing[p] += 1
                        except (TypeError, ValueError):
                            missing[p] += 1
                del vals
            order_pos = list(range(total_matched))
            if desc:
                order_pos.sort(key=lambda p: (missing[p], -sums[p], surviving[p]))
            else:
                order_pos.sort(key=lambda p: (missing[p], sums[p], surviving[p]))
            sorted_idxs = [surviving[p] for p in order_pos]
        else:
            tk = term_keys[0]
            desc = dir_vals[0] == "DESC"
            vals = self._extract_col_for_indices(
                tk, surviving, target_role=target_role,
                role_engine=role_engine, active_role_cache=active_role_cache,
            )
            use_nulls_last = tk in nulls_last_keys
            is_str_col = tk in str_sort_cols
            non_null = [p for p in range(total_matched) if vals[p] is not None]
            nulls = [p for p in range(total_matched) if vals[p] is None]
            if is_str_col:
                if desc:
                    non_null.sort(key=lambda p: surviving[p])
                    non_null.sort(key=lambda p: vals[p], reverse=True)
                    ordered = non_null + nulls
                else:
                    non_null.sort(key=lambda p: (vals[p], surviving[p]))
                    ordered = (non_null + nulls) if use_nulls_last else (nulls + non_null)
            else:
                if desc:
                    non_null.sort(key=lambda p: (-vals[p], surviving[p]))
                    ordered = non_null + nulls
                else:
                    non_null.sort(key=lambda p: (vals[p], surviving[p]))
                    ordered = (non_null + nulls) if use_nulls_last else (nulls + non_null)
            sorted_idxs = [surviving[p] for p in ordered]
            del vals

        if limit > 0:
            return sorted_idxs[offset : offset + limit], total_matched
        return sorted_idxs, total_matched

    def uids_for_indices(self, indices: Sequence[int]) -> list[int]:
        if not indices:
            return []
        uids, _none_v = self._decode_col_i64(1)
        n = len(uids)
        return [int(uids[i]) for i in indices if 0 <= i < n]


def scan_club_managers_rust(
    game_db: bytes,
    team_ids: array,
    team_club_uids: array,
    team_slots: bytes,
    closed_club_spans: array,
    sorted_player_pidxs: array,
    layout_blob: bytes,
) -> dict[int, tuple[int, int, int, int, int, int, int, int, int, int, str]]:
    """Run parallel Rust head-manager scan over raw game_db (~30-60 ms).

    Returns map: club_uid -> (team_slot, ca, pa, nation_id, birth_year, birth_doy, wage,
                              first_id, surname_id, common_id, legal_name).
    """
    if not isinstance(game_db, (bytes, bytearray)) or not isinstance(team_slots, (bytes, bytearray)) or not isinstance(layout_blob, (bytes, bytearray)):
        raise TypeError("scan_club_managers_rust requires bytes game_db, team_slots, and layout_blob")
    for name_a, arr in (
        ("team_ids", team_ids),
        ("team_club_uids", team_club_uids),
        ("closed_club_spans", closed_club_spans),
        ("sorted_player_pidxs", sorted_player_pidxs),
    ):
        if not isinstance(arr, array) or arr.typecode != "I" or arr.itemsize != 4:
            raise TypeError(f"scan_club_managers_rust requires array('I') (u32) for {name_a}")
    game_db_b = bytes(game_db) if not isinstance(game_db, bytes) else game_db
    team_slots_b = bytes(team_slots) if not isinstance(team_slots, bytes) else team_slots
    layout_b = bytes(layout_blob) if not isinstance(layout_blob, bytes) else layout_blob
    n_teams = min(len(team_ids), len(team_club_uids), len(team_slots_b))
    db_ptr = ctypes.cast(ctypes.c_char_p(game_db_b), ctypes.c_void_p) if game_db_b else None
    t_ptr = _ptr_of(team_ids) if n_teams > 0 else None
    tc_ptr = _ptr_of(team_club_uids) if n_teams > 0 else None
    ts_ptr = ctypes.cast(ctypes.c_char_p(team_slots_b), ctypes.c_void_p) if n_teams > 0 else None
    sp_ptr = _ptr_of(closed_club_spans) if len(closed_club_spans) > 0 else None
    pp_ptr = _ptr_of(sorted_player_pidxs) if len(sorted_player_pidxs) > 0 else None
    p = ctypes.c_void_p()
    ln = ctypes.c_size_t()
    rc = int(_rlib().fm_cs_scan_club_managers(
        db_ptr, len(game_db_b),
        t_ptr, tc_ptr, ts_ptr, n_teams,
        sp_ptr, len(closed_club_spans),
        pp_ptr, len(sorted_player_pidxs),
        layout_b, len(layout_b),
        ctypes.byref(p), ctypes.byref(ln),
    ))
    if rc != 0:
        return {}
    buf = _take_rust_bytes(p, int(ln.value))
    if len(buf) < 4:
        return {}
    cnt = struct.unpack_from("<I", buf, 0)[0]
    off = 4
    rec_unpack = struct.Struct("<IBhhiHHIIIIH").unpack_from
    rec_sz = 35
    out: dict[int, tuple[int, int, int, int, int, int, int, int, int, int, str]] = {}
    for _ in range(cnt):
        if off + rec_sz > len(buf):
            break
        cuid, tslot, ca, pa, nid, byear, bdoy, wage, fid, sid, cid, llen = rec_unpack(buf, off)
        off += rec_sz
        if off + llen > len(buf):
            break
        lname = buf[off : off + llen].decode("utf-8", errors="replace") if llen > 0 else ""
        off += llen
        out[int(cuid)] = (
            int(tslot), int(ca), int(pa), int(nid), int(byear), int(bdoy), int(wage),
            int(fid), int(sid), int(cid), lname,
        )
    return out


_CLUB_COLOR_NONE = 0xFF000000


def scan_club_colors_rust(game_db: bytes, club_count: int) -> array:
    """Run parallel Rust FM27 24-bit club color scanner (~8 ms for all 26,000+ clubs).

    Returns array('I') of length 2 * club_count: pairs (bg_rgb, fg_rgb) per club_index.
    """
    out = array("I")
    if club_count <= 0 or not isinstance(game_db, (bytes, bytearray)) or len(game_db) < 4096:
        return out
    db_b = bytes(game_db) if not isinstance(game_db, bytes) else game_db
    db_ptr = ctypes.cast(ctypes.c_char_p(db_b), ctypes.c_void_p)
    p = ctypes.c_void_p()
    ln = ctypes.c_size_t()
    rc = int(_rlib().fm_cs_scan_club_colors(
        db_ptr, len(db_b), int(club_count) & 0xFFFFFFFF, ctypes.byref(p), ctypes.byref(ln),
    ))
    if rc != 0:
        return out
    buf = _take_rust_bytes(p, int(ln.value))
    if len(buf) >= 8:
        usable = (len(buf) // 4) * 4
        out.frombytes(buf[:usable])
    return out


def pack_club_colors_blob(colors_arr: array, uid_by_club_index: Any) -> bytes:
    """Pack valid (club_uid, bg_rgb, fg_rgb) triples into compact binary blob for FmStore."""
    n_pairs = len(colors_arr) // 2
    if n_pairs <= 0 or not uid_by_club_index:
        return b""
    pack_item = struct.Struct("<qII").pack
    items: list[bytes] = []
    for cidx, cuid in uid_by_club_index.items():
        idx_i = int(cidx)
        if 0 <= idx_i < n_pairs:
            bg = int(colors_arr[idx_i * 2])
            fg = int(colors_arr[idx_i * 2 + 1])
            if bg != _CLUB_COLOR_NONE:
                items.append(pack_item(int(cuid), bg, fg))
    if not items:
        return b""
    return struct.pack("<I", len(items)) + b"".join(items)
