# language: Python 3.11+, file: logic/rust_bridge.py, target: Zero-copy GIL-releasing C-ABI bridge to fm_rust_core native SIMD/Rayon library
from __future__ import annotations

import ctypes
import math
import os
import struct
import sys
import threading
from array import array
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from dwrs import DwrsEngine
    from parallel_eval import CancelToken, PlayerSlab

LOGIC_DIR = Path(__file__).resolve().parent
# Primary path inside logic/data/native/ is synced automatically by v1.0.0/v1.0.1+ in-app updaters.
NATIVE_DIRS: tuple[Path, ...] = (LOGIC_DIR / "data" / "native", LOGIC_DIR / "native")

_EXPECTED_CORE_VERSION = 104

PLAYER_ROW_STRUCT = struct.Struct("<Qq5Ii4I2i11Ii8H19B5x")
SEASON_STAT_STRUCT = struct.Struct("<6Id")

_PACK_PLAN_HDR = struct.Struct("<ddH").pack
_PACK_ATTR_ITEM = struct.Struct("<Bd21d").pack
_PACK_OPT_SINGLE = struct.Struct("<BBd21d").pack
_PACK_OPT_WF = struct.Struct("<BBBd21d").pack
_PACK_OPT_POS_FAM = struct.Struct("<BHd21d").pack
_PACK_SYN_HDR = struct.Struct("<dBB").pack
_PACK_SYN_TERM = struct.Struct("<BBH21d").pack
_PACK_20D = struct.Struct("<20d").pack
_PACK_U8 = struct.Struct("<B").pack
_PACK_U16 = struct.Struct("<H").pack
_PACK_DEV_HDR = struct.Struct("<BBd").pack
_PACK_21D = struct.Struct("<21d").pack
_PACK_3D = struct.Struct("<ddd").pack
_PACK_65D = struct.Struct("<65d").pack


def _native_lib_candidates() -> tuple[Path, ...]:
    if os.name == "nt":
        names = ("fm_rust_core.dll",)
    elif sys.platform == "darwin":
        names = ("libfm_rust_core.dylib", "fm_rust_core.dylib")
    else:
        names = ("libfm_rust_core.so", "fm_rust_core.so")
    return tuple(ndir / nm for ndir in NATIVE_DIRS for nm in names)


def _cleanup_stale_old_dlls() -> None:
    scan_dirs = (*NATIVE_DIRS, LOGIC_DIR, LOGIC_DIR.parent)
    for ndir in scan_dirs:
        if not ndir.is_dir():
            continue
        try:
            for item in ndir.iterdir():
                if item.is_file() and ".old_upd" in item.name:
                    try:
                        item.unlink()
                    except OSError:
                        pass
        except OSError:
            pass


def _load_native_core() -> Any | None:
    _cleanup_stale_old_dlls()
    for cand in _native_lib_candidates():
        if not cand.is_file():
            continue
        try:
            # ctypes.CDLL (cdecl without PYFUNCTYPE) automatically releases the Python GIL
            # across every native call while keeping passed buffer arguments alive.
            lib = ctypes.CDLL(str(cand))
            lib.fm_core_version.argtypes = []
            lib.fm_core_version.restype = ctypes.c_uint32
            if int(lib.fm_core_version()) != _EXPECTED_CORE_VERSION:
                continue

            lib.fm_release_workers.argtypes = []
            lib.fm_release_workers.restype = ctypes.c_int32

            lib.fm_eval_role_plans.argtypes = [
                ctypes.c_char_p,   # attr_ptr (*const u8)
                ctypes.c_char_p,   # pos_ptr (*const u8)
                ctypes.c_char_p,   # dense_ptr (*const u8)
                ctypes.c_size_t,   # n_players
                ctypes.c_char_p,   # plans_blob_ptr (*const u8)
                ctypes.c_size_t,   # plans_blob_len
                ctypes.c_void_p,   # out_ptrs (*const *mut f64)
                ctypes.c_size_t,   # n_plans
                ctypes.c_void_p,   # cancel_ptr (*const AtomicU8)
            ]
            lib.fm_eval_role_plans.restype = ctypes.c_int32

            lib.fm_eval_groups.argtypes = [
                ctypes.c_char_p,   # attr_ptr
                ctypes.c_char_p,   # pos_ptr
                ctypes.c_char_p,   # dev_ptr
                ctypes.c_char_p,   # age_ptr
                ctypes.c_char_p,   # dense_ptr
                ctypes.c_size_t,   # n_players
                ctypes.c_void_p,   # idx_ptr (*const u32, or NULL)
                ctypes.c_size_t,   # total_targets
                ctypes.c_uint32,   # flags
                ctypes.c_uint8,    # min_pos_rating
                ctypes.c_char_p,   # dev_blob_ptr (or NULL)
                ctypes.c_size_t,   # dev_blob_len
                ctypes.c_char_p,   # sum_blob_ptr (or NULL)
                ctypes.c_size_t,   # sum_blob_len
                ctypes.c_void_p,   # out_dev_ptr (*mut f64, or NULL)
                ctypes.c_void_p,   # out_pos_ptr (*mut u16, or NULL)
                ctypes.c_void_p,   # out_sum_ptr (*mut u16, or NULL)
                ctypes.c_void_p,   # cancel_ptr (*const AtomicU8, or NULL)
            ]
            lib.fm_eval_groups.restype = ctypes.c_int32

            lib.fm_decode_save_players.argtypes = [
                ctypes.c_char_p,   # db_ptr
                ctypes.c_size_t,   # db_len
                ctypes.c_size_t,   # name_pools_end
                ctypes.c_void_p,   # first_ptr (*const u64)
                ctypes.c_size_t,   # first_len
                ctypes.c_void_p,   # surname_ptr
                ctypes.c_size_t,   # surname_len
                ctypes.c_void_p,   # common_ptr
                ctypes.c_size_t,   # common_len
                ctypes.c_char_p,   # layout_ptr
                ctypes.c_size_t,   # layout_len
                ctypes.c_uint32,   # clock_year
                ctypes.c_uint8,    # clock_month
                ctypes.c_uint8,    # clock_day
                ctypes.c_void_p,   # team_ids_ptr (*const u32)
                ctypes.c_void_p,   # team_club_uids_ptr (*const u32)
                ctypes.c_size_t,   # team_len
                ctypes.c_void_p,   # hg_idx_keys_ptr (*const u32)
                ctypes.c_void_p,   # hg_idx_vals_ptr (*const u32)
                ctypes.c_size_t,   # hg_idx_len
                ctypes.c_void_p,   # out_status (*mut i32)
            ]
            lib.fm_decode_save_players.restype = ctypes.c_void_p

            lib.fm_save_result_buf.argtypes = [
                ctypes.c_void_p,   # handle
                ctypes.c_uint32,   # kind
                ctypes.c_void_p,   # out_ptr (*mut *const u8)
                ctypes.c_void_p,   # out_len (*mut usize)
            ]
            lib.fm_save_result_buf.restype = ctypes.c_size_t

            lib.fm_free_save_result.argtypes = [ctypes.c_void_p]
            lib.fm_free_save_result.restype = None

            lib.fm_decode_season_stats.argtypes = [
                ctypes.c_char_p,   # body_ptr
                ctypes.c_size_t,   # body_len
                ctypes.c_char_p,   # layout_ptr
                ctypes.c_size_t,   # layout_len
                ctypes.c_void_p,   # out_ptr (*mut OutSeasonEntry)
                ctypes.c_size_t,   # out_cap
            ]
            lib.fm_decode_season_stats.restype = ctypes.c_int64

            lib.fm_import_save_to_sqlite.argtypes = [
                ctypes.c_char_p,   # db_ptr
                ctypes.c_size_t,   # db_len
                ctypes.c_size_t,   # name_pools_end
                ctypes.c_void_p,   # first_ptr
                ctypes.c_size_t,   # first_len
                ctypes.c_void_p,   # surname_ptr
                ctypes.c_size_t,   # surname_len
                ctypes.c_void_p,   # common_ptr
                ctypes.c_size_t,   # common_len
                ctypes.c_uint32,   # clock_year
                ctypes.c_uint8,    # clock_month
                ctypes.c_uint8,    # clock_day
                ctypes.c_char_p,   # save_layout_ptr
                ctypes.c_size_t,   # save_layout_len
                ctypes.c_char_p,   # club_layout_ptr
                ctypes.c_size_t,   # club_layout_len
                ctypes.c_char_p,   # season_frames_ptr
                ctypes.c_size_t,   # season_frames_len
                ctypes.c_char_p,   # season_layout_ptr
                ctypes.c_size_t,   # season_layout_len
                ctypes.c_uint8,    # min_pos_rating
                ctypes.c_char_p,   # dev_blob_ptr
                ctypes.c_size_t,   # dev_blob_len
                ctypes.c_char_p,   # sum_blob_ptr
                ctypes.c_size_t,   # sum_blob_len
                ctypes.c_char_p,   # extras_ptr
                ctypes.c_size_t,   # extras_len
                ctypes.c_char_p,   # sqlite_path_ptr
                ctypes.c_size_t,   # sqlite_path_len
                ctypes.c_char_p,   # sqlite_hint_ptr
                ctypes.c_size_t,   # sqlite_hint_len
                ctypes.c_uint32,   # managed_db_id_hint
                ctypes.c_uint32,   # managed_uid_override
                ctypes.c_void_p,   # out_managed_uid (*mut i64)
                ctypes.c_void_p,   # out_managed_nation_id (*mut i64)
                ctypes.c_void_p,   # out_managed_name_ptr (*mut u8)
                ctypes.c_size_t,   # out_managed_name_cap
                ctypes.c_void_p,   # out_managed_name_len (*mut usize)
            ]
            lib.fm_import_save_to_sqlite.restype = ctypes.c_int64
            return lib
        except OSError:
            continue
    return None


_LIB = _load_native_core()
HAS_RUST_CORE: bool = _LIB is not None

# Strictly bounded LRU caches for compiled wire blobs (zero per-query serialization cost).
_BRIDGE_CACHE_LOCK = threading.Lock()
_SINGLE_PLAN_CACHE_MAX = 256
_SINGLE_PLAN_CACHE: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()

_PLANS_BLOB_CACHE_MAX = 64
_PLANS_BLOB_CACHE: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()

_DEV_BLOB_CACHE_MAX = 32
_DEV_BLOB_CACHE: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()

_SUM_BLOB_CACHE_MAX = 16
_SUM_BLOB_CACHE: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()


def _pack_single_plan(spec: tuple[Any, ...]) -> bytes:
    with _BRIDGE_CACHE_LOCK:
        cached = _SINGLE_PLAN_CACHE.get(spec)
        if cached is not None:
            _SINGLE_PLAN_CACHE.move_to_end(spec)
            return cached

    vec_items, synergies, prof_item, sport_item, wf_item, pos_fam_item, denom, min_cov = spec
    parts: list[bytes] = [_PACK_PLAN_HDR(float(denom), float(min_cov), len(vec_items))]
    for idx, weight, table in vec_items:
        parts.append(_PACK_ATTR_ITEM(int(idx), float(weight), *table[:21]))

    if prof_item is not None:
        p_idx, w_p, t_p = prof_item
        parts.append(_PACK_OPT_SINGLE(1, int(p_idx), float(w_p), *t_p[:21]))
    else:
        parts.append(_PACK_U8(0))

    if sport_item is not None:
        s_idx, w_s, t_s = sport_item
        parts.append(_PACK_OPT_SINGLE(1, int(s_idx), float(w_s), *t_s[:21]))
    else:
        parts.append(_PACK_U8(0))

    if wf_item is not None:
        lf_idx, rf_idx, w_wf, t_wf = wf_item
        parts.append(_PACK_OPT_WF(1, int(lf_idx), int(rf_idx), float(w_wf), *t_wf[:21]))
    else:
        parts.append(_PACK_U8(0))

    if pos_fam_item is not None:
        pmask, w_pf, t_pf = pos_fam_item
        parts.append(_PACK_OPT_POS_FAM(1, int(pmask), float(w_pf), *t_pf[:21]))
    else:
        parts.append(_PACK_U8(0))

    parts.append(_PACK_U16(len(synergies)))
    for w_syn, out_curve, syn_terms in synergies:
        has_oc = 1 if out_curve is not None else 0
        parts.append(_PACK_SYN_HDR(float(w_syn), has_oc, len(syn_terms)))
        if out_curve is not None:
            parts.append(_PACK_20D(*out_curve[:20]))
        for kind, idx, pmask, shape21 in syn_terms:
            parts.append(_PACK_SYN_TERM(int(kind), int(idx), int(pmask), *shape21[:21]))

    blob = b"".join(parts)
    with _BRIDGE_CACHE_LOCK:
        _SINGLE_PLAN_CACHE[spec] = blob
        _SINGLE_PLAN_CACHE.move_to_end(spec)
        while len(_SINGLE_PLAN_CACHE) > _SINGLE_PLAN_CACHE_MAX:
            _SINGLE_PLAN_CACHE.popitem(last=False)
    return blob


def pack_plans_blob(specs: Sequence[tuple[Any, ...]]) -> bytes:
    key = tuple(specs)
    with _BRIDGE_CACHE_LOCK:
        cached = _PLANS_BLOB_CACHE.get(key)
        if cached is not None:
            _PLANS_BLOB_CACHE.move_to_end(key)
            return cached
    blob = _PACK_U16(len(key)) + b"".join(_pack_single_plan(sp) for sp in key)
    with _BRIDGE_CACHE_LOCK:
        _PLANS_BLOB_CACHE[key] = blob
        _PLANS_BLOB_CACHE.move_to_end(key)
        while len(_PLANS_BLOB_CACHE) > _PLANS_BLOB_CACHE_MAX:
            _PLANS_BLOB_CACHE.popitem(last=False)
    return blob


def pack_dev_blob(dev_kernel: tuple[Any, ...]) -> bytes:
    with _BRIDGE_CACHE_LOCK:
        cached = _DEV_BLOB_CACHE.get(dev_kernel)
        if cached is not None:
            _DEV_BLOB_CACHE.move_to_end(dev_kernel)
            return cached

    (
        is_emp,
        gap_aware,
        ca_scale,
        prof_lut,
        amb_lut,
        det_lut,
        wr_lut,
        avail_lut,
        nf_bonus,
        inj_pen,
        age_out,
        age_gk,
        post_peak,
    ) = dev_kernel

    parts: list[bytes] = [
        _PACK_DEV_HDR(1 if is_emp else 0, 1 if gap_aware else 0, float(ca_scale)),
        _PACK_21D(*prof_lut[:21]),
        _PACK_21D(*amb_lut[:21]),
        _PACK_21D(*det_lut[:21]),
        _PACK_21D(*wr_lut[:21]),
        _PACK_21D(*avail_lut[:21]),
        _PACK_3D(float(nf_bonus), float(inj_pen), float(post_peak)),
    ]
    if is_emp:
        for ry, ar, ec in age_out:
            parts.append(_PACK_3D(float(ry), float(ar), float(ec)))
        for ry, ar, ec in age_gk:
            parts.append(_PACK_3D(float(ry), float(ar), float(ec)))
    else:
        parts.append(_PACK_65D(*age_out[:65]))

    blob = b"".join(parts)
    with _BRIDGE_CACHE_LOCK:
        _DEV_BLOB_CACHE[dev_kernel] = blob
        _DEV_BLOB_CACHE.move_to_end(dev_kernel)
        while len(_DEV_BLOB_CACHE) > _DEV_BLOB_CACHE_MAX:
            _DEV_BLOB_CACHE.popitem(last=False)
    return blob


def clear_bridge_caches() -> None:
    """Drop serialized plan/dev/summary FFI blob caches to keep idle memory minimal."""
    with _BRIDGE_CACHE_LOCK:
        _SINGLE_PLAN_CACHE.clear()
        _PLANS_BLOB_CACHE.clear()
        _DEV_BLOB_CACHE.clear()
        _SUM_BLOB_CACHE.clear()


def _pack_u16_pairs(pairs: Sequence[tuple[int, int]]) -> bytes:
    n = len(pairs)
    if n == 0:
        return _PACK_U16(0)
    flat = array("H", [0]) * (1 + n * 2)
    flat[0] = n
    k = 1
    for a, b in pairs:
        flat[k] = a
        flat[k + 1] = b
        k += 2
    if sys.byteorder != "little":
        flat.byteswap()
    return flat.tobytes()


def pack_summary_blob(summary_dispatch: tuple[Any, ...]) -> bytes:
    with _BRIDGE_CACHE_LOCK:
        cached = _SUM_BLOB_CACHE.get(summary_dispatch)
        if cached is not None:
            _SUM_BLOB_CACHE.move_to_end(summary_dispatch)
            return cached

    (
        plan_specs,
        pos_nat_ip,
        pos_nat_oop,
        gk_pure_ip,
        gk_pure_oop,
        out_pure_ip,
        out_pure_oop,
    ) = summary_dispatch

    parts: list[bytes] = [pack_plans_blob(plan_specs)]
    for b in range(14):
        parts.append(_pack_u16_pairs(pos_nat_ip[b]))
    for b in range(14):
        parts.append(_pack_u16_pairs(pos_nat_oop[b]))
    parts.append(_pack_u16_pairs(gk_pure_ip))
    parts.append(_pack_u16_pairs(gk_pure_oop))
    parts.append(_pack_u16_pairs(out_pure_ip))
    parts.append(_pack_u16_pairs(out_pure_oop))

    blob = b"".join(parts)
    with _BRIDGE_CACHE_LOCK:
        _SUM_BLOB_CACHE[summary_dispatch] = blob
        _SUM_BLOB_CACHE.move_to_end(summary_dispatch)
        while len(_SUM_BLOB_CACHE) > _SUM_BLOB_CACHE_MAX:
            _SUM_BLOB_CACHE.popitem(last=False)
    return blob


def _cancel_ptr_and_anchor(cancel: CancelToken | None) -> tuple[int, Any]:
    if cancel is None:
        return 0, None
    flag_buf = cancel._flag
    c_view = ctypes.c_uint8.from_buffer(flag_buf)
    return ctypes.addressof(c_view), c_view


def release_rust_workers() -> bool:
    """Drop the native Rayon worker pool cleanly so 0 background threads remain when idle."""
    if _LIB is None:
        return False
    return bool(_LIB.fm_release_workers())


def eval_role_plans_rust(
    slab: PlayerSlab,
    plan_specs: dict[int, tuple[Any, ...]],
    cancel: CancelToken | None = None,
) -> dict[int, array]:
    """
    Zero-copy multi-core SIMD evaluation of compiled RolePlans directly into Python array('d') buffers.
    Releases the GIL across the entire Rayon batch.
    """
    if _LIB is None:
        raise RuntimeError("fm_rust_core native library is not loaded")
    n = slab.count
    if n == 0 or not plan_specs:
        return {}
    if cancel is not None and cancel.cancelled:
        raise InterruptedError("Query cancelled")

    ordered_items = list(plan_specs.items())
    k_plans = len(ordered_items)
    p_blob = pack_plans_blob([sp for _, sp in ordered_items])

    PtrArray = ctypes.c_void_p * k_plans
    out_ptrs = PtrArray()
    contiguous = slab.row_id_contiguous
    out_arrays: dict[int, array] = {}
    scratch_arrays: list[array] = []

    for idx, (pidx, _sp) in enumerate(ordered_items):
        if contiguous:
            # Allocate final row_id-indexed array once (length n + 1) and write directly at &arr[1]!
            arr = array("d", [-1.0]) * (n + 1)
            base_addr, _ = arr.buffer_info()
            out_ptrs[idx] = base_addr + 8
            out_arrays[pidx] = arr
        else:
            tmp = array("d", [-1.0]) * n
            base_addr, _ = tmp.buffer_info()
            out_ptrs[idx] = base_addr
            scratch_arrays.append(tmp)

    c_ptr, c_anchor = _cancel_ptr_and_anchor(cancel)
    pos_arg = slab.pos_buf if (slab.pos_buf and len(slab.pos_buf) >= n * 14) else None
    rc = int(
        _LIB.fm_eval_role_plans(
            slab.attr_buf,
            pos_arg,
            slab.dense_attr,
            n,
            p_blob,
            len(p_blob),
            ctypes.addressof(out_ptrs),
            k_plans,
            c_ptr,
        )
    )
    del c_anchor
    if rc == 1:
        raise InterruptedError("Query cancelled")
    if rc != 0:
        raise RuntimeError(f"fm_eval_role_plans failed with code {rc}")

    if not contiguous:
        rids = slab.row_ids
        max_rid = slab.max_row_id
        for idx, (pidx, _sp) in enumerate(ordered_items):
            tmp = scratch_arrays[idx]
            arr = array("d", [-1.0]) * (max_rid + 1)
            for i in range(n):
                arr[rids[i]] = tmp[i]
            out_arrays[pidx] = arr

    return out_arrays


def eval_groups_rust(
    slab: PlayerSlab,
    target_indices: array | None,
    engine: DwrsEngine,
    dev_cfg: dict[str, Any],
    groups: set[str],
    min_pos_rating: int,
    cancel: CancelToken | None = None,
) -> tuple[array | None, array | None, array | None]:
    """
    Zero-copy fused multi-core evaluation of derived player groups directly into array('d') / array('H').
    """
    if _LIB is None:
        raise RuntimeError("fm_rust_core native library is not loaded")
    total = len(target_indices) if target_indices is not None else slab.count
    n_players = slab.count
    if total == 0 or n_players == 0 or not groups:
        return None, None, None
    if cancel is not None and cancel.cancelled:
        raise InterruptedError("Query cancelled")

    flags = 0
    if "development" in groups:
        flags |= 1
    if "position" in groups:
        flags |= 2
    if "best_ip" in groups:
        flags |= 4
    if "best_oop" in groups:
        flags |= 8
    if "pure_ip" in groups:
        flags |= 16
    if "pure_oop" in groups:
        flags |= 32
    if flags == 0:
        return None, None, None

    need_dev = (flags & 1) != 0
    need_pos = (flags & 2) != 0
    need_sum = (flags & (4 | 8 | 16 | 32)) != 0

    if need_dev:
        from dev import compile_dev_kernel
        dev_blob: bytes | None = pack_dev_blob(compile_dev_kernel(dev_cfg))
        dev_arr: array | None = array("d", [-1.0]) * (total * 3)
        dev_out_ptr = dev_arr.buffer_info()[0]
    else:
        dev_blob = None
        dev_arr = None
        dev_out_ptr = 0

    if need_pos:
        pos_arr: array | None = array("H", [0]) * (total * 2)
        pos_out_ptr = pos_arr.buffer_info()[0]
    else:
        pos_arr = None
        pos_out_ptr = 0

    if need_sum:
        sum_blob: bytes | None = pack_summary_blob(engine.summary_dispatch)
        sum_arr: array | None = array("H", [0]) * (total * 8)
        sum_out_ptr = sum_arr.buffer_info()[0]
    else:
        sum_blob = None
        sum_arr = None
        sum_out_ptr = 0

    idx_anchor: array | None = None
    if target_indices is not None:
        if target_indices.typecode == "I" and target_indices.itemsize == 4:
            idx_anchor = target_indices
        else:
            idx_anchor = array("I" if array("I").itemsize == 4 else "L", target_indices)
        idx_ptr = idx_anchor.buffer_info()[0]
    else:
        idx_ptr = 0

    c_ptr, c_anchor = _cancel_ptr_and_anchor(cancel)
    rc = int(
        _LIB.fm_eval_groups(
            slab.attr_buf,
            slab.pos_buf,
            slab.dev_buf,
            slab.age_known,
            slab.dense_attr,
            n_players,
            idx_ptr,
            total,
            flags,
            max(1, min(20, int(min_pos_rating))),
            dev_blob,
            len(dev_blob) if dev_blob is not None else 0,
            sum_blob,
            len(sum_blob) if sum_blob is not None else 0,
            dev_out_ptr,
            pos_out_ptr,
            sum_out_ptr,
            c_ptr,
        )
    )
    del c_anchor, idx_anchor
    if rc == 1:
        raise InterruptedError("Query cancelled")
    if rc != 0:
        raise RuntimeError(f"fm_eval_groups failed with code {rc}")

    return dev_arr, pos_arr, sum_arr


# -----------------------------------------------------------------------------
# Dynamic Save Layout Serialization & Compatibility Check (Zero Hardcoding)
# -----------------------------------------------------------------------------
_PACK_U32 = struct.Struct("<I").pack
_PACK_I32 = struct.Struct("<i").pack

_REQUIRED_PLAYER_LAYOUT_ATTRS = (
    "marker", "marker_offset", "pindex_offset", "uid_offset", "uid_copy_offset",
    "object_kind_offset", "allocated_uid_minimum", "player_kinds",
    "home_reputation_offset", "current_reputation_offset", "world_reputation_offset",
    "current_ability_offset", "potential_ability_offset", "reputation_bucket_offset",
    "team_id_offset", "current_ability_range", "potential_ability_range",
    "reputation_bucket_range", "edited_ability_maximum", "edited_attribute_maximum",
    "ratings_offset", "ratings_count", "rating_range", "attributes_offset",
    "attribute_count", "attribute_range", "left_foot_index", "right_foot_index",
    "transfer_value_offset", "transfer_value_placeholder", "height_offset",
    "decode_extent", "position_codes", "attribute_field_order",
)
_REQUIRED_PERSON_LAYOUT_ATTRS = (
    "window_start_offset", "personality_offset_from_birth", "personality_count",
    "personality_range", "date_zero_bytes_offset_from_birth", "date_zero_bytes_count",
    "legal_name_length_min", "legal_name_length_max", "name_id_limit",
    "first_name_id_offset_from_block_start", "surname_id_offset_from_block_start",
    "common_name_id_offset_from_block_start", "legal_name_length_offset_from_block_start",
    "legal_name_offset_from_block_start", "trait_bits_offset_from_block_start",
    "nation_id_offset_from_birth", "relation_present_offset_from_birth",
    "relation_count_offset_from_birth", "relation_entries_offset_from_birth",
    "relation_entry_bytes", "relation_referenced_offset_in_entry",
    "relation_kind_role_offset_in_entry", "relation_qualifier_offset_in_entry",
    "second_nation_pair", "home_grown_nation_pair", "home_grown_club_pair",
    "require_unique_candidate",
)
_REQUIRED_CONTRACT_LAYOUT_ATTRS = (
    "tag", "chain_window_start_offset", "chain_window_end_offset", "selector_offset",
    "start_offset", "team_id_offset", "wage_offset", "tail_base_offset",
    "tail_step_bytes", "tail_max_event_count", "tail_sentinel_byte_value",
    "tail_sentinel_byte_offset", "tail_sentinel_word_value", "tail_sentinel_word_offset",
    "tail_e24_offset", "tail_end_offset", "tail_printed_start_offset",
    "tail_squad_status_offset", "tail_event_count_offset", "loan_block_max_event_count",
    "nonterms_block_prefix", "clause_step_bytes", "clause_max_count",
    "clause_ff_offset", "clause_ff_count", "clause_zero_offset", "clause_zero_count",
    "clause_count_offset", "clause_entries_offset", "clause_entry_bytes",
    "clause_value_offset", "clause_parameter_offset", "clause_kind_offset",
    "clause_team_marker_id_bytes", "clause_competition_count_bytes",
    "clause_competition_item_bytes", "clause_competition_item_prefix",
    "clause_competition_max_count", "clause_award_flag_bytes",
    "clause_award_count_bytes", "clause_award_item_bytes", "clause_award_item_prefix",
    "clause_award_max_count", "clause_trailer_bytes", "head_gate_offset",
    "head_gate_value", "head_type_offset", "fallback_start_from_record",
    "fallback_end_margin", "fallback_gate_length", "fallback_nonzero_offset",
    "fallback_nonzero_length", "fallback_end_date_offset", "fallback_start_date_offset",
)
_REQUIRED_SEASON_LAYOUT_ATTRS = (
    "section_schema", "line_marker", "line_bytes", "header_bytes", "block_bytes",
    "footer_bytes", "own_slots", "other_team_slots", "other_team_lead_bytes",
    "maximum_other_teams", "maximum_rating_items", "rating_item_bytes",
    "maximum_form_entries", "form_entry_bytes", "require_unique_keys", "slot_kinds",
    "fields", "rating_sum_offset", "rated_appearances_offset", "rating_scale",
)


def _pack_bytes_u16(b: bytes) -> bytes:
    return _PACK_U16(len(b)) + b


def _validate_contract_layout(cl: Any) -> bool:
    if cl.clause_entry_bytes != cl.clause_step_bytes:
        return False
    empty_lists = (
        cl.clause_competition_count_bytes
        + cl.clause_award_flag_bytes
        + cl.clause_trailer_bytes
    )
    if cl.clause_entries_offset != -empty_lists:
        return False
    if cl.clause_zero_offset != cl.clause_ff_offset + cl.clause_ff_count:
        return False
    if cl.clause_count_offset != cl.clause_zero_offset + cl.clause_zero_count:
        return False
    if cl.tail_sentinel_word_offset != cl.tail_sentinel_byte_offset + 1:
        return False
    if int(cl.fallback_nonzero_length) < 1:
        return False
    return True


def pack_save_layout_blob(player_layout: Any, person_layout: Any, contract_layout: Any) -> bytes:
    """Serialize fmsave layout dataclasses into the Rust SAVE_LAYOUT_WIRE_VERSION=1 header."""
    from dwrs import ATTR_FMSAVE_SPECS, POSITION_TO_FMSAVE

    # Build attribute index permutation inside raw_attribute_bytes (length attribute_count)
    fields = list(player_layout.attribute_field_order)
    for idx in sorted((int(player_layout.left_foot_index), int(player_layout.right_foot_index))):
        fields.insert(idx, "")
    attr_49_src = bytes(fields.index(name) for grp, name in ATTR_FMSAVE_SPECS if grp == "attributes")
    if len(attr_49_src) != 49:
        raise ValueError("Incompatible player attribute layout")

    dev_names = (
        "determination",
        "work_rate",
        "natural_fitness",
        "injury_proneness",
        "consistency",
        "important_matches",
        "versatility",
        "dirtiness",
    )
    dev_attr_src = bytes(fields.index(n) for n in dev_names)

    pos_codes_upper = [str(c).upper() for c in player_layout.position_codes]
    pos_src = bytes(pos_codes_upper.index(str(field).upper()) for _, field in POSITION_TO_FMSAVE)

    second_nat_key = (int(person_layout.second_nation_pair[1]) << 8) | int(person_layout.second_nation_pair[0])
    hg_nat_key = (int(person_layout.home_grown_nation_pair[1]) << 8) | int(person_layout.home_grown_nation_pair[0])
    hg_club_key = (int(person_layout.home_grown_club_pair[1]) << 8) | int(person_layout.home_grown_club_pair[0])

    # Contract tail min size & head span
    from fmsave.readers.contracts import _build_head_struct, _build_tail_struct
    tail_min_size = _build_tail_struct(contract_layout).size
    head_struct, head_struct_off = _build_head_struct(contract_layout)
    head_end_off = head_struct_off + head_struct.size
    tail_sig = bytes([int(contract_layout.tail_sentinel_byte_value)]) + _PACK_U32(int(contract_layout.tail_sentinel_word_value))

    p_kinds = bytes(int(k) for k in player_layout.player_kinds)
    parts: list[bytes] = [
        _PACK_U32(1),  # SAVE_LAYOUT_WIRE_VERSION
        _pack_bytes_u16(bytes(player_layout.marker)),
        _PACK_I32(int(player_layout.marker_offset)),
        _PACK_I32(int(player_layout.pindex_offset)),
        _PACK_I32(int(player_layout.uid_offset)),
        _PACK_I32(int(player_layout.uid_copy_offset)),
        _PACK_I32(int(player_layout.object_kind_offset)),
        _PACK_U32(int(player_layout.allocated_uid_minimum)),
        _PACK_U8(len(p_kinds)),
        p_kinds,
        _PACK_I32(int(player_layout.home_reputation_offset)),
        _PACK_I32(int(player_layout.current_reputation_offset)),
        _PACK_I32(int(player_layout.world_reputation_offset)),
        _PACK_I32(int(player_layout.current_ability_offset)),
        _PACK_I32(int(player_layout.potential_ability_offset)),
        _PACK_I32(int(player_layout.reputation_bucket_offset)),
        _PACK_I32(int(player_layout.team_id_offset)),
        _PACK_I32(int(player_layout.current_ability_range[0])),
        _PACK_I32(int(player_layout.current_ability_range[1])),
        _PACK_I32(int(player_layout.potential_ability_range[0])),
        _PACK_I32(int(player_layout.potential_ability_range[1])),
        _PACK_U8(int(player_layout.reputation_bucket_range[0])),
        _PACK_U8(int(player_layout.reputation_bucket_range[1])),
        _PACK_I32(-1 if player_layout.edited_ability_maximum is None else int(player_layout.edited_ability_maximum)),
        _PACK_I32(-1 if player_layout.edited_attribute_maximum is None else int(player_layout.edited_attribute_maximum)),
        _PACK_I32(int(player_layout.ratings_offset)),
        _PACK_U16(int(player_layout.ratings_count)),
        _PACK_U8(int(player_layout.rating_range[0])),
        _PACK_U8(int(player_layout.rating_range[1])),
        _PACK_I32(int(player_layout.attributes_offset)),
        _PACK_U16(int(player_layout.attribute_count)),
        _PACK_U8(int(player_layout.attribute_range[0])),
        _PACK_U8(int(player_layout.attribute_range[1])),
        _PACK_U16(int(player_layout.left_foot_index)),
        _PACK_U16(int(player_layout.right_foot_index)),
        _PACK_I32(int(player_layout.transfer_value_offset)),
        _PACK_U32(int(player_layout.transfer_value_placeholder)),
        _PACK_I32(int(player_layout.height_offset)),
        _PACK_U16(int(player_layout.decode_extent)),
        pos_src,
        attr_49_src,
        dev_attr_src,
        # PersonBlockLayout
        _PACK_I32(int(person_layout.window_start_offset)),
        _PACK_I32(int(person_layout.personality_offset_from_birth)),
        _PACK_U8(int(person_layout.personality_count)),
        _PACK_U8(int(person_layout.personality_range[0])),
        _PACK_U8(int(person_layout.personality_range[1])),
        _PACK_I32(int(person_layout.date_zero_bytes_offset_from_birth)),
        _PACK_U8(int(person_layout.date_zero_bytes_count)),
        _PACK_U16(int(person_layout.legal_name_length_min)),
        _PACK_U16(int(person_layout.legal_name_length_max)),
        _PACK_U32(int(person_layout.name_id_limit)),
        _PACK_I32(int(person_layout.first_name_id_offset_from_block_start)),
        _PACK_I32(int(person_layout.surname_id_offset_from_block_start)),
        _PACK_I32(int(person_layout.common_name_id_offset_from_block_start)),
        _PACK_I32(int(person_layout.legal_name_length_offset_from_block_start)),
        _PACK_I32(int(person_layout.legal_name_offset_from_block_start)),
        _PACK_I32(int(person_layout.trait_bits_offset_from_block_start)),
        _PACK_I32(int(person_layout.nation_id_offset_from_birth)),
        _PACK_I32(int(person_layout.relation_present_offset_from_birth)),
        _PACK_I32(int(person_layout.relation_count_offset_from_birth)),
        _PACK_I32(int(person_layout.relation_entries_offset_from_birth)),
        _PACK_U16(int(person_layout.relation_entry_bytes)),
        _PACK_U16(int(person_layout.relation_referenced_offset_in_entry)),
        _PACK_U16(int(person_layout.relation_kind_role_offset_in_entry)),
        _PACK_U16(int(person_layout.relation_qualifier_offset_in_entry)),
        _PACK_U16(second_nat_key),
        _PACK_U16(hg_nat_key),
        _PACK_U16(hg_club_key),
        _PACK_U8(1 if person_layout.require_unique_candidate else 0),
        # ContractLayout
        _pack_bytes_u16(bytes(contract_layout.tag)),
        _PACK_I32(int(contract_layout.chain_window_start_offset)),
        _PACK_I32(int(contract_layout.chain_window_end_offset)),
        _PACK_I32(int(contract_layout.selector_offset)),
        _PACK_I32(int(contract_layout.start_offset)),
        _PACK_I32(int(contract_layout.team_id_offset)),
        _PACK_I32(int(contract_layout.wage_offset)),
        _PACK_I32(int(contract_layout.tail_base_offset)),
        _PACK_U16(int(contract_layout.tail_step_bytes)),
        _PACK_U16(int(contract_layout.tail_max_event_count)),
        _pack_bytes_u16(tail_sig),
        _PACK_U16(int(contract_layout.tail_sentinel_byte_offset)),
        _PACK_U16(int(contract_layout.tail_e24_offset)),
        _PACK_U16(int(contract_layout.tail_end_offset)),
        _PACK_U16(int(contract_layout.tail_printed_start_offset)),
        _PACK_U16(int(contract_layout.tail_squad_status_offset)),
        _PACK_U16(int(contract_layout.tail_event_count_offset)),
        _PACK_U16(int(tail_min_size)),
        _PACK_U16(int(contract_layout.loan_block_max_event_count)),
        _pack_bytes_u16(bytes(contract_layout.nonterms_block_prefix)),
        _PACK_U16(int(contract_layout.clause_step_bytes)),
        _PACK_U16(int(contract_layout.clause_max_count)),
        _PACK_I32(int(contract_layout.clause_ff_offset)),
        _PACK_U16(int(contract_layout.clause_ff_count)),
        _PACK_I32(int(contract_layout.clause_zero_offset)),
        _PACK_U16(int(contract_layout.clause_zero_count)),
        _PACK_I32(int(contract_layout.clause_count_offset)),
        _PACK_I32(int(contract_layout.clause_entries_offset)),
        _PACK_U16(int(contract_layout.clause_entry_bytes)),
        _PACK_U16(int(contract_layout.clause_value_offset)),
        _PACK_U16(int(contract_layout.clause_parameter_offset)),
        _PACK_U16(int(contract_layout.clause_kind_offset)),
        _PACK_U16(int(contract_layout.clause_team_marker_id_bytes)),
        _PACK_U8(int(contract_layout.clause_competition_count_bytes)),
        _PACK_U16(int(contract_layout.clause_competition_item_bytes)),
        _pack_bytes_u16(bytes(contract_layout.clause_competition_item_prefix)),
        _PACK_U16(int(contract_layout.clause_competition_max_count)),
        _PACK_U8(int(contract_layout.clause_award_flag_bytes)),
        _PACK_U8(int(contract_layout.clause_award_count_bytes)),
        _PACK_U16(int(contract_layout.clause_award_item_bytes)),
        _pack_bytes_u16(bytes(contract_layout.clause_award_item_prefix)),
        _PACK_U16(int(contract_layout.clause_award_max_count)),
        _PACK_U16(int(contract_layout.clause_trailer_bytes)),
        _PACK_I32(int(contract_layout.head_gate_offset)),
        _PACK_U16(int(contract_layout.head_gate_value)),
        _PACK_I32(int(contract_layout.head_type_offset)),
        _PACK_I32(int(head_end_off)),
        _PACK_I32(int(contract_layout.fallback_start_from_record)),
        _PACK_I32(int(contract_layout.fallback_end_margin)),
        _PACK_U16(int(contract_layout.fallback_gate_length)),
        _PACK_U16(int(contract_layout.fallback_nonzero_offset)),
        _PACK_U16(int(contract_layout.fallback_nonzero_length)),
        _PACK_U16(int(contract_layout.fallback_end_date_offset)),
        _PACK_U16(int(contract_layout.fallback_start_date_offset)),
    ]
    return b"".join(parts)


_SEASON_FIELD_WIDTH = {"B": 1, "H": 2, "I": 4}


def pack_season_layout_blob(season_layout: Any) -> bytes:
    """Serialize fmsave SeasonStatsLayout into SEASON_LAYOUT_WIRE_VERSION=1 binary header."""
    from fmsave.models.season_stats import SeasonStatsKind

    kind_map = {
        SeasonStatsKind.INTERNATIONAL: 0,
        SeasonStatsKind.LEAGUE: 1,
        SeasonStatsKind.CUP: 2,
        SeasonStatsKind.CONTINENTAL: 3,
        SeasonStatsKind.OVERALL: 4,
    }
    slot_bytes = bytes(kind_map.get(SeasonStatsKind(k), 255) for k in season_layout.slot_kinds)

    by_name = {
        name: (int(offset), _SEASON_FIELD_WIDTH[code])
        for name, offset, code, _ in season_layout.fields
        if code in _SEASON_FIELD_WIDTH
    }
    by_off = {int(offset): _SEASON_FIELD_WIDTH[code] for _, offset, code, _ in season_layout.fields if code in _SEASON_FIELD_WIDTH}

    st_off, st_w = by_name["starts"]
    su_off, su_w = by_name["substitute_appearances"]
    go_off, go_w = by_name["goals"]
    as_off, as_w = by_name["assists"]
    rs_off = int(season_layout.rating_sum_offset)
    rs_w = by_off.get(rs_off, 2)
    ra_off = int(season_layout.rated_appearances_offset)
    ra_w = by_off.get(ra_off, 1)

    return b"".join([
        _PACK_U32(1),  # SEASON_LAYOUT_WIRE_VERSION
        _PACK_U16(int(season_layout.section_schema)),
        _pack_bytes_u16(bytes(season_layout.line_marker)),
        _PACK_U16(int(season_layout.line_bytes)),
        _PACK_U16(int(season_layout.header_bytes)),
        _PACK_U16(int(season_layout.block_bytes)),
        _PACK_U16(int(season_layout.footer_bytes)),
        _PACK_U16(int(season_layout.own_slots)),
        _PACK_U16(int(season_layout.other_team_slots)),
        _PACK_U16(int(season_layout.other_team_lead_bytes)),
        _PACK_U16(int(season_layout.maximum_other_teams)),
        _PACK_U16(int(season_layout.maximum_rating_items)),
        _PACK_U16(int(season_layout.rating_item_bytes)),
        _PACK_U16(int(season_layout.maximum_form_entries)),
        _PACK_U16(int(season_layout.form_entry_bytes)),
        _PACK_U8(1 if season_layout.require_unique_keys else 0),
        _pack_bytes_u16(slot_bytes),
        _PACK_U16(st_off), _PACK_U8(st_w),
        _PACK_U16(su_off), _PACK_U8(su_w),
        _PACK_U16(go_off), _PACK_U8(go_w),
        _PACK_U16(as_off), _PACK_U8(as_w),
        _PACK_U16(rs_off), _PACK_U8(rs_w),
        _PACK_U16(ra_off), _PACK_U8(ra_w),
        _PACK_U32(int(season_layout.rating_scale)),
    ])


def check_save_parser_compatibility(fmsave_mod: Any | None = None, info: Any | None = None) -> dict[str, Any]:
    """Verify whether the loaded fm_rust_core matches the installed fmsave layout schemas & API."""
    if _LIB is None:
        return {
            "compatible": False,
            "reason": "rust_missing",
            "detail": "Native Rust core binary (fm_rust_core) is missing or outdated.",
            "core_version": 0,
            "fmsave_version": "",
        }
    try:
        core_ver = int(_LIB.fm_core_version())
    except Exception:
        core_ver = 0
    if core_ver < _EXPECTED_CORE_VERSION or not hasattr(_LIB, "fm_decode_save_players"):
        return {
            "compatible": False,
            "reason": "rust_outdated",
            "detail": f"Rust core ABI v{core_ver} is older than required v{_EXPECTED_CORE_VERSION}.",
            "core_version": core_ver,
            "fmsave_version": "",
        }

    try:
        if fmsave_mod is None:
            import fmsave as _fm
            fmsave_mod = _fm
        fm_ver = str(getattr(fmsave_mod, "__version__", "") or "")
        from fmsave._layouts import (
            ContractLayout,
            PersonBlockLayout,
            PlayerRecordLayout,
            SeasonStatsLayout,
            find_layout,
        )
        from fmsave.readers.contracts import _build_head_struct, _build_tail_struct
    except Exception as exc:
        return {
            "compatible": False,
            "reason": "fmsave_layout_api_changed",
            "detail": f"Installed fmsave layout API differs from Rust decoder expectations ({type(exc).__name__}).",
            "core_version": core_ver,
            "fmsave_version": str(getattr(fmsave_mod, "__version__", "") or "") if fmsave_mod is not None else "",
        }

    # Verify required attributes on the reference or active save layouts
    try:
        game = getattr(info, "game", None) or "FM27"
        build = getattr(info, "build", None) or "27.0.0+2486695"
        schemas = getattr(info, "section_schemas", None) or {"game_db": 4000}
        schema = schemas.get("game_db", 4000)

        p_lay = find_layout(PlayerRecordLayout, "game_db", schema, build).layout
        per_lay = find_layout(PersonBlockLayout, "game_db", schema, build).layout
        c_lay = find_layout(ContractLayout, "game_db", schema, build).layout
        s_lay = find_layout(SeasonStatsLayout, "unlisted_after_non_pl_hist_ls", None, build).layout

        for req_list, obj in (
            (_REQUIRED_PLAYER_LAYOUT_ATTRS, p_lay),
            (_REQUIRED_PERSON_LAYOUT_ATTRS, per_lay),
            (_REQUIRED_CONTRACT_LAYOUT_ATTRS, c_lay),
            (_REQUIRED_SEASON_LAYOUT_ATTRS, s_lay),
        ):
            for attr in req_list:
                if not hasattr(obj, attr):
                    return {
                        "compatible": False,
                        "reason": "rust_outdated",
                        "detail": f"Installed fmsave ({fm_ver}) introduced/renamed layout field '{attr}'.",
                        "core_version": core_ver,
                        "fmsave_version": fm_ver,
                    }

        if int(per_lay.personality_count) != 8 or int(per_lay.personality_range[0]) == 0:
            return {
                "compatible": False,
                "reason": "rust_outdated",
                "detail": "Person block personality shape unsupported by current Rust decoder.",
                "core_version": core_ver,
                "fmsave_version": fm_ver,
            }
        if not _validate_contract_layout(c_lay):
            return {
                "compatible": False,
                "reason": "rust_outdated",
                "detail": f"Contract clause/tail invariant unsupported for {game} ({build}).",
                "core_version": core_ver,
                "fmsave_version": fm_ver,
            }
        _ = _build_tail_struct(c_lay)
        _ = _build_head_struct(c_lay)
        _ = pack_save_layout_blob(p_lay, per_lay, c_lay)
        _ = pack_season_layout_blob(s_lay)
    except Exception as exc:
        return {
            "compatible": False,
            "reason": "rust_outdated",
            "detail": f"Rust decoder incompatible with fmsave {fm_ver or 'current'}: {exc}",
            "core_version": core_ver,
            "fmsave_version": fm_ver,
        }

    return {
        "compatible": True,
        "reason": "ok",
        "detail": f"Rust multi-core v{core_ver} compatible with fmsave {fm_ver or 'installed'}.",
        "core_version": core_ver,
        "fmsave_version": fm_ver,
    }


def decode_season_stats_rust_with_frame(
    save: Any, season_layout: Any
) -> tuple[dict[int, tuple[int, int, int, int, float | None]], bytes | None]:
    """Decode FM season-statistics section in Rust AND return the raw matched frame body (single read!)."""
    if _LIB is None:
        raise RuntimeError("fm_rust_core not loaded")
    from fmsave._container import read_chosen_region_frames, region_frame_heads
    from fmsave._errors import ReaderCheckError
    from fmsave.readers._common import SPAN_REGION

    index = save._container_index
    header = b"\x03\x01tad." + _PACK_U16(int(season_layout.section_schema))
    spans = [sp for sp, hd in region_frame_heads(index, SPAN_REGION, len(header)) if hd == header]
    if not spans:
        raise ReaderCheckError("Missing season-statistics frame")
    sl_blob = pack_season_layout_blob(season_layout)

    out_map: dict[int, tuple[int, int, int, int, float | None]] | None = None
    matched_body: bytes | None = None
    for body in read_chosen_region_frames(index, SPAN_REGION, spans):
        need = int(_LIB.fm_decode_season_stats(body, len(body), sl_blob, len(sl_blob), 0, 0))
        if need < 0:
            continue
        if need == 0:
            if out_map is not None:
                raise ReaderCheckError("Multiple season-statistics frames")
            out_map = {}
            matched_body = bytes(body)
            continue
        buf = ctypes.create_string_buffer(need * SEASON_STAT_STRUCT.size)
        got = int(
            _LIB.fm_decode_season_stats(
                body, len(body), sl_blob, len(sl_blob), ctypes.addressof(buf), need
            )
        )
        if got != need:
            continue
        if out_map is not None:
            raise ReaderCheckError("Multiple season-statistics frames")
        parsed: dict[int, tuple[int, int, int, int, float | None]] = {}
        for key, caps, apps, goals, assists, has_avg, avg_r in SEASON_STAT_STRUCT.iter_unpack(
            memoryview(buf).cast("B")
        ):
            if key > 0:
                ar_f = float(avg_r)
                parsed[key - 1] = (
                    caps,
                    apps,
                    goals,
                    assists,
                    round(ar_f, 2) if (has_avg and math.isfinite(ar_f)) else None,
                )
        out_map = parsed
        matched_body = bytes(body)
    if out_map is None:
        raise ReaderCheckError("No valid season-statistics frame")
    return out_map, matched_body


def decode_season_stats_rust(save: Any, season_layout: Any) -> dict[int, tuple[int, int, int, int, float | None]]:
    """Decode FM season-statistics section in Rust; returns map pindex -> (caps, apps, goals, assists, avg_rating)."""
    out_map, _ = decode_season_stats_rust_with_frame(save, season_layout)
    return out_map


def decode_save_players_rust(
    game_db: bytes,
    name_pools: Any,
    layout_blob: bytes,
    clock: Any,
    club_index: Any,
) -> tuple[bytes, bytes, bytes, bytes, bytes, bytes, bytes, int]:
    """Decode all unambiguous player records in Rayon Rust.

    Returns (rows_bytes, var_bytes, attr_bytes, pos_bytes, dev_bytes, age_bytes, dense_bytes, count).
    """
    if _LIB is None:
        raise RuntimeError("fm_rust_core not loaded")

    def _u64_arr(vals: Any) -> tuple[array, int]:
        if getattr(vals, "typecode", None) == "Q" and getattr(vals, "itemsize", 0) == 8 and sys.byteorder == "little":
            return vals, (vals.buffer_info()[0] if len(vals) > 0 else 0)
        cp = array("Q", vals)
        if sys.byteorder != "little":
            cp.byteswap()
        return cp, (cp.buffer_info()[0] if len(cp) > 0 else 0)

    fn_arr, fn_ptr = _u64_arr(name_pools.first_names.entry_offsets)
    sn_arr, sn_ptr = _u64_arr(name_pools.surnames.entry_offsets)
    cn_arr, cn_ptr = _u64_arr(name_pools.common_names.entry_offsets)

    affiliate = club_index.affiliate_team_to_club
    team_pairs = sorted(
        (int(tid), int(affiliate[tid][0] if tid in affiliate else storing_cuid))
        for tid, (storing_cuid, _slot) in club_index.team_to_club.items()
    )
    t_keys = array("I", (k for k, _ in team_pairs))
    t_vals = array("I", (v for _, v in team_pairs))
    if sys.byteorder != "little":
        t_keys.byteswap()
        t_vals.byteswap()

    hg_pairs = sorted((int(k), int(v)) for k, v in club_index.uid_by_club_index.items())
    hg_keys = array("I", (k for k, _ in hg_pairs))
    hg_vals = array("I", (v for _, v in hg_pairs))
    if sys.byteorder != "little":
        hg_keys.byteswap()
        hg_vals.byteswap()

    status = ctypes.c_int32(-1)
    handle = _LIB.fm_decode_save_players(
        game_db,
        len(game_db),
        int(name_pools.end_offset),
        fn_ptr,
        len(fn_arr),
        sn_ptr,
        len(sn_arr),
        cn_ptr,
        len(cn_arr),
        layout_blob,
        len(layout_blob),
        int(clock.year),
        int(clock.month),
        int(clock.day),
        t_keys.buffer_info()[0] if team_pairs else 0,
        t_vals.buffer_info()[0] if team_pairs else 0,
        len(team_pairs),
        hg_keys.buffer_info()[0] if hg_pairs else 0,
        hg_vals.buffer_info()[0] if hg_pairs else 0,
        len(hg_pairs),
        ctypes.byref(status),
    )
    del fn_arr, sn_arr, cn_arr, t_keys, t_vals, hg_keys, hg_vals
    if not handle or int(status.value) != 0:
        if handle:
            _LIB.fm_free_save_result(handle)
        raise RuntimeError(f"Rust player decode fallback (status={int(status.value)})")

    try:
        out_p = ctypes.c_void_p()
        out_n = ctypes.c_size_t()
        bufs: list[bytes] = []
        count = 0
        for kind in range(7):
            cnt = int(_LIB.fm_save_result_buf(handle, kind, ctypes.byref(out_p), ctypes.byref(out_n)))
            if kind == 0:
                count = cnt
            sz = int(out_n.value)
            if sz > 0 and out_p.value:
                bufs.append(ctypes.string_at(out_p.value, sz))
            else:
                bufs.append(b"")
        return bufs[0], bufs[1], bufs[2], bufs[3], bufs[4], bufs[5], bufs[6], count
    finally:
        _LIB.fm_free_save_result(handle)


def _pack_record_steps(steps: Sequence[Any]) -> bytes:
    parts = [_PACK_U16(len(steps))]
    for s in steps:
        if getattr(s, "strings", 0):
            raise ValueError("Unsupported RecordStep.strings != 0 in ClubTableLayout")
        parts.append(struct.pack("<BHH", int(s.count_bytes), int(s.lead_bytes), int(s.tail_bytes)))
    return b"".join(parts)


def _pack_club_table_layout(tl: Any) -> bytes:
    parts = [
        struct.pack(
            "<HIIBBHHI",
            int(tl.header_bytes),
            int(tl.count_range[0]),
            int(tl.count_range[1]),
            int(tl.ordinary_variant),
            int(tl.extended_variant),
            int(tl.extended_prefix_bytes),
            int(tl.prefix_bytes),
            int(tl.max_name_bytes),
        ),
        _pack_record_steps(tl.after_names),
        struct.pack(
            "<BBBI",
            int(tl.base_finance_tag),
            int(tl.full_finance_tag),
            int(tl.empty_finance_tag),
            int(tl.base_finance_bytes),
        ),
        _pack_record_steps(tl.full_finance),
        _pack_record_steps(tl.after_finance),
        _PACK_U32(int(tl.max_entries)),
    ]
    return b"".join(parts)


def pack_club_layouts_blob(club_layouts: Any, full_save_min_bytes: int) -> bytes:
    """Serialize fmsave ClubLayouts (records, table, fallback_table, team_lists, statuses) for Rust."""
    rec = club_layouts.records
    tl = club_layouts.team_lists
    st = club_layouts.statuses
    parts: list[bytes] = [
        struct.pack("<IHI", 0x464D4342, 1, int(full_save_min_bytes)),  # 'FMCB' v1
        _pack_bytes_u16(bytes(rec.anchor)),
        struct.pack(
            "<10i4I",
            int(rec.anchor_offset),
            int(rec.club_index_offset),
            int(rec.uid_offset),
            int(rec.uid_copy_offset),
            int(rec.zero_byte_offset),
            int(rec.nation_offset),
            int(rec.fa_nation_offset),
            int(rec.nation_copy_offset),
            int(rec.city_offset),
            int(rec.long_name_offset),
            int(rec.nation_id_range[0]),
            int(rec.nation_id_range[1]),
            int(rec.max_name_bytes),
            int(rec.stop_gap_bytes),
        ),
        _pack_club_table_layout(club_layouts.table),
    ]
    if club_layouts.fallback_table is not None:
        parts.append(b"\x01")
        parts.append(_pack_club_table_layout(club_layouts.fallback_table))
    else:
        parts.append(b"\x00")
    parts.extend([
        _pack_bytes_u16(bytes(tl.null_date_triple)),
        _pack_bytes_u16(bytes(tl.float_anchor)),
        struct.pack(
            "<iIiHBHBHiBBIIBB",
            int(tl.float_anchor_offset),
            int(tl.minimum_float_anchor_record_offset),
            int(tl.counts_offset),
            int(tl.first_entry_bytes),
            int(tl.first_entry_lead_byte),
            int(tl.second_entry_bytes),
            int(tl.second_entry_lead_byte),
            int(tl.filler_bytes),
            int(tl.gender_offset_from_team_count),
            int(tl.team_count_range[0]),
            int(tl.team_count_range[1]),
            int(tl.team_id_range[0]),
            int(tl.team_id_range[1]),
            int(tl.affiliate_count_range[0]),
            int(tl.affiliate_count_range[1]),
        ),
        struct.pack(
            "<iIiBBiHHII",
            int(st.ordinal_offset),
            int(st.ordinal_limit),
            int(st.kind_offset),
            int(st.normal_kind),
            int(st.stub_kind),
            int(st.reputation_offset),
            int(st.reputation_range[0]),
            int(st.reputation_range[1]),
            int(st.search_window_bytes),
            int(st.maximum_leading_misses),
        ),
    ])
    return b"".join(parts)


def pack_write_extras_blob(
    nations: dict[int, tuple[str, str, str]],
    roles: Sequence[str],
    squad_labels: dict[int, str],
    attr_indices: tuple[int, int, int, int],
    meta_pairs: Sequence[tuple[str, str]],
) -> bytes:
    """Serialize nation table, role names, squad labels, attr indices, and meta pairs for Rust SQLite writer."""
    parts: list[bytes] = [
        struct.pack("<IBBBBI", 0x464D4558, *attr_indices, len(nations)),  # 'FMEX'
    ]
    for nid, (flag, lbl, key) in nations.items():
        parts.append(_PACK_U32(int(nid)))
        parts.append(_pack_bytes_u16(flag.encode("utf-8")))
        parts.append(_pack_bytes_u16(lbl.encode("utf-8")))
        parts.append(_pack_bytes_u16(key.encode("utf-8")))
    parts.append(_PACK_U16(len(roles)))
    for r in roles:
        parts.append(_pack_bytes_u16(r.encode("utf-8")))
    parts.append(_PACK_U16(len(squad_labels)))
    for code, lbl in squad_labels.items():
        parts.append(_PACK_U16(int(code)))
        parts.append(_pack_bytes_u16(lbl.encode("utf-8")))
    parts.append(_PACK_U16(len(meta_pairs)))
    for k, v in meta_pairs:
        parts.append(_pack_bytes_u16(k.encode("utf-8")))
        parts.append(_pack_bytes_u16(v.encode("utf-8")))
    return b"".join(parts)


def _sqlite_lib_hint() -> bytes:
    """Locate Python's already-loaded SQLite shared library path as a fallback hint for Rust."""
    if os.name == "nt":
        for base in (Path(sys.base_prefix), Path(sys.executable).parent):
            for cand in (base / "DLLs" / "sqlite3.dll", base / "sqlite3.dll"):
                if cand.is_file():
                    return str(cand).encode("utf-8")
    return b""


def import_save_direct_rust(
    game_db: bytes,
    name_pools: Any,
    save_layout_blob: bytes,
    club_layout_blob: bytes,
    season_frames_blob: bytes,
    season_layout_blob: bytes,
    clock: Any,
    engine: DwrsEngine,
    dev_cfg: dict[str, Any],
    min_pos_rating: int,
    extras_blob: bytes,
    db_path: Path,
    *,
    managed_db_id_hint: int | None = None,
    managed_uid_override: int | None = None,
) -> tuple[int, int | None, str, int | None]:
    """Run concurrent clubs+players+stats decode, DWRS/Dev evaluation, and direct SQLite write in Rust.

    Returns (player_count, managed_club_uid, managed_club_name, managed_nation_id).
    """
    if _LIB is None or not hasattr(_LIB, "fm_import_save_to_sqlite"):
        raise RuntimeError("fm_rust_core v103 direct importer unavailable")

    def _u64_arr(vals: Any) -> tuple[array, int]:
        a = array("Q", vals)
        if sys.byteorder != "little":
            a.byteswap()
        return a, (a.buffer_info()[0] if len(a) else 0)

    fn_arr, fn_ptr = _u64_arr(name_pools.first_names.entry_offsets)
    sn_arr, sn_ptr = _u64_arr(name_pools.surnames.entry_offsets)
    cn_arr, cn_ptr = _u64_arr(name_pools.common_names.entry_offsets)

    from dev import compile_dev_kernel
    dev_blob = pack_dev_blob(compile_dev_kernel(dev_cfg))
    sum_blob = pack_summary_blob(engine.summary_dispatch)
    db_path_b = str(db_path).encode("utf-8")
    hint_b = _sqlite_lib_hint()

    out_m_uid = ctypes.c_int64(-1)
    out_m_nat = ctypes.c_int64(-1)
    out_m_name = ctypes.create_string_buffer(256)
    out_m_nlen = ctypes.c_size_t(0)

    rc = int(
        _LIB.fm_import_save_to_sqlite(
            game_db,
            len(game_db),
            int(name_pools.end_offset),
            fn_ptr,
            len(fn_arr),
            sn_ptr,
            len(sn_arr),
            cn_ptr,
            len(cn_arr),
            int(clock.year),
            int(clock.month),
            int(clock.day),
            save_layout_blob,
            len(save_layout_blob),
            club_layout_blob,
            len(club_layout_blob),
            season_frames_blob if season_frames_blob else None,
            len(season_frames_blob),
            season_layout_blob if season_layout_blob else None,
            len(season_layout_blob),
            int(min_pos_rating),
            dev_blob,
            len(dev_blob),
            sum_blob,
            len(sum_blob),
            extras_blob,
            len(extras_blob),
            db_path_b,
            len(db_path_b),
            hint_b if hint_b else None,
            len(hint_b),
            0xFFFFFFFF if managed_db_id_hint is None else int(managed_db_id_hint),
            0xFFFFFFFF if managed_uid_override is None else int(managed_uid_override),
            ctypes.byref(out_m_uid),
            ctypes.byref(out_m_nat),
            ctypes.addressof(out_m_name),
            256,
            ctypes.byref(out_m_nlen),
        )
    )
    del fn_arr, sn_arr, cn_arr
    if rc < 0:
        raise RuntimeError(f"Rust direct SQLite import failed (rc={rc})")

    m_uid = None if int(out_m_uid.value) < 0 else int(out_m_uid.value)
    m_nat = None if int(out_m_nat.value) < 0 else int(out_m_nat.value)
    nlen = int(out_m_nlen.value)
    m_name = out_m_name.raw[:nlen].decode("utf-8", "replace") if nlen > 0 else ""
    return rc, m_uid, m_name, m_nat


