// C-ABI entrypoints for fm_compact_store (zero external deps, GIL-releasing via ctypes.CDLL)
#![allow(clippy::missing_safety_doc)]

pub mod clubs;
pub mod cm;
pub mod dag;
pub mod rans;
pub mod stats;
pub mod store;

use std::collections::{HashMap, HashSet};
use std::slice;

use store::{
    FmStore, PredecodedExport, FLAG_IS_FREE, FLAG_GENDER_SHIFT, FLAG_ON_LOAN, FLAG_RC_NONE,
    DEV_NONE, SCORE_NONE,
};

const STORE_ABI_VERSION: u32 = 2;

fn return_owned_vec(v: Vec<u8>, out_ptr: *mut *mut u8, out_len: *mut usize) {
    if out_ptr.is_null() || out_len.is_null() {
        return;
    }
    let mut b = v.into_boxed_slice();
    let len = b.len();
    let ptr = b.as_mut_ptr();
    std::mem::forget(b);
    unsafe {
        *out_ptr = ptr;
        *out_len = len;
    }
}

#[no_mangle]
pub extern "C" fn fm_cs_version() -> u32 {
    STORE_ABI_VERSION
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_free_buf(ptr: *mut u8, len: usize) {
    if !ptr.is_null() && len > 0 {
        let _ = Box::from_raw(slice::from_raw_parts_mut(ptr, len));
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_free(handle: *mut FmStore) {
    if !handle.is_null() {
        let _ = Box::from_raw(handle);
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_build_from_packed(
    in_ptr: *const u8,
    in_len: usize,
    out_handle: *mut *mut FmStore,
) -> i32 {
    if in_ptr.is_null() || out_handle.is_null() {
        return -1;
    }
    let data = slice::from_raw_parts(in_ptr, in_len);
    match FmStore::build_from_packed(data) {
        Ok(st) => {
            *out_handle = Box::into_raw(Box::new(st));
            0
        }
        Err(_) => -2,
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_from_wire(
    wire_ptr: *const u8,
    wire_len: usize,
    out_handle: *mut *mut FmStore,
) -> i32 {
    if wire_ptr.is_null() || out_handle.is_null() {
        return -1;
    }
    let data = slice::from_raw_parts(wire_ptr, wire_len);
    match FmStore::from_wire(data) {
        Ok(st) => {
            *out_handle = Box::into_raw(Box::new(st));
            0
        }
        Err(_) => -2,
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_to_wire(
    handle: *const FmStore,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    return_owned_vec(st.to_wire(), out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_get_count(handle: *const FmStore) -> u32 {
    if handle.is_null() { return 0; }
    (*handle).count as u32
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_get_club_count(handle: *const FmStore) -> u32 {
    if handle.is_null() { return 0; }
    (*handle).club_count as u32
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_memory_bytes(handle: *const FmStore, core_only: u8) -> u64 {
    if handle.is_null() { return 0; }
    let st = &*handle;
    if core_only != 0 { st.core_memory_bytes() } else { st.total_memory_bytes() }
}

#[cfg(target_os = "windows")]
#[link(name = "kernel32")]
extern "system" {
    fn GetProcessHeap() -> *mut std::ffi::c_void;
    fn HeapCompact(hHeap: *mut std::ffi::c_void, dwFlags: u32) -> usize;
}

#[inline]
fn compact_os_heap() {
    #[cfg(target_os = "windows")]
    unsafe {
        let h = GetProcessHeap();
        if !h.is_null() {
            HeapCompact(h, 0);
        }
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_release_caches(handle: *mut FmStore) {
    if !handle.is_null() {
        (*handle).release_caches();
        compact_os_heap();
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_set_min_pos_rating(handle: *mut FmStore, min_pos: u8) {
    if !handle.is_null() {
        let clamped = min_pos.clamp(1, 20);
        if (*handle).min_pos_rating != clamped {
            (*handle).min_pos_rating = clamped;
            (*handle).release_stats_cache();
            (*handle).release_clubs_cache();
        }
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_get_min_pos_rating(handle: *const FmStore) -> u8 {
    if handle.is_null() {
        15
    } else {
        (*handle).min_pos_rating
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_get_meta_json(
    handle: *const FmStore,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    return_owned_vec((*handle).meta_json.clone(), out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_set_meta_json(
    handle: *mut FmStore,
    ptr: *const u8,
    len: usize,
) -> i32 {
    if handle.is_null() || ptr.is_null() { return -1; }
    (*handle).meta_json = slice::from_raw_parts(ptr, len).to_vec();
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_get_dict(
    handle: *const FmStore,
    name_ptr: *const u8,
    name_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() || name_ptr.is_null() { return -1; }
    let nm = std::str::from_utf8(slice::from_raw_parts(name_ptr, name_len)).unwrap_or("");
    let raw = (*handle).dec_dict(nm);
    return_owned_vec(raw, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_build_slab(
    handle: *const FmStore,
    out_attr: *mut u8,
    out_pos: *mut u8,
    out_dev: *mut u8,
    out_age_known: *mut u8,
    out_dense: *mut u8,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    if n == 0 { return 0; }
    if out_attr.is_null() || out_pos.is_null() || out_dev.is_null() || out_age_known.is_null() || out_dense.is_null() {
        return -1;
    }
    st.build_slab_into(
        slice::from_raw_parts_mut(out_attr, n * 54),
        slice::from_raw_parts_mut(out_pos, n * 14),
        slice::from_raw_parts_mut(out_dev, n * 28),
        slice::from_raw_parts_mut(out_age_known, n),
        slice::from_raw_parts_mut(out_dense, n),
    );
    0
}

// Derived group caching (group_id: 0=development, 1=best_ip, 2=best_oop, 3=pure_ip, 4=pure_oop)
fn group_key(gid: u8) -> Option<(&'static str, &'static str, &'static str)> {
    match gid {
        0 => Some(("lazy_development", "dev_pct", "proj_ca")),
        1 => Some(("lazy_best_ip", "best_ip_role", "best_ip_score")),
        2 => Some(("lazy_best_oop", "best_oop_role", "best_oop_score")),
        3 => Some(("lazy_pure_ip", "pure_ip_role", "pure_ip_score")),
        4 => Some(("lazy_pure_oop", "pure_oop_role", "pure_oop_score")),
        _ => None,
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_has_derived(
    handle: *const FmStore,
    gid: u8,
    sig_ptr: *const u8,
    sig_len: usize,
) -> u8 {
    if handle.is_null() || sig_ptr.is_null() { return 0; }
    let st = &*handle;
    let (sk, c1, c2) = match group_key(gid) { Some(x) => x, None => return 0 };
    let sig = slice::from_raw_parts(sig_ptr, sig_len);
    let ok = st.derived_sigs.get(sk).map(|v| v.as_slice() == sig).unwrap_or(false)
        && st.derived_cols.contains_key(c1)
        && st.derived_cols.contains_key(c2)
        && (gid != 0 || st.derived_cols.contains_key("ga_dev_pct"));
    if ok { 1 } else { 0 }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_set_derived_dev(
    handle: *mut FmStore,
    sig_ptr: *const u8,
    sig_len: usize,
    dev_f64_ptr: *const f64,
    age_known_ptr: *const u8,
) -> i32 {
    if handle.is_null() || (sig_len > 0 && sig_ptr.is_null()) { return -1; }
    let st = &mut *handle;
    let n = st.count;
    if n > 0 && (dev_f64_ptr.is_null() || age_known_ptr.is_null()) { return -1; }
    let dev = if n > 0 { slice::from_raw_parts(dev_f64_ptr, n * 3) } else { &[] };
    let ak = if n > 0 { slice::from_raw_parts(age_known_ptr, n) } else { &[] };
    let mut dp = vec![DEV_NONE; n];
    let mut gdp = vec![DEV_NONE; n];
    let mut pca = vec![DEV_NONE; n];
    for i in 0..n {
        if ak[i] != 0 {
            let o3 = 3 * i;
            dp[i] = (dev[o3] * 100.0).round().clamp(-32767.0, 32767.0) as i16;
            gdp[i] = (dev[o3 + 1] * 100.0).round().clamp(-32767.0, 32767.0) as i16;
            pca[i] = (dev[o3 + 2] * 100.0).round().clamp(-32767.0, 32767.0) as i16;
        }
    }
    st.derived_cols.insert("dev_pct".to_string(), cm::compress_fast(&store::pack_i16_transposed(&dp)));
    st.derived_cols.insert("ga_dev_pct".to_string(), cm::compress_fast(&store::pack_i16_transposed(&gdp)));
    st.derived_cols.insert("proj_ca".to_string(), cm::compress_fast(&store::pack_i16_transposed(&pca)));
    let sig_b = if sig_len > 0 { slice::from_raw_parts(sig_ptr, sig_len).to_vec() } else { Vec::new() };
    st.derived_sigs.insert("lazy_development".to_string(), sig_b);
    st.release_stats_cache();
    st.release_clubs_cache();
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_set_derived_dwrs_sum(
    handle: *mut FmStore,
    gid: u8,
    sig_ptr: *const u8,
    sig_len: usize,
    roles_nul_ptr: *const u8,
    roles_nul_len: usize,
    sum_u16_ptr: *const u16,
    grp_off: usize,
) -> i32 {
    if handle.is_null() || gid == 0 || grp_off > 6 || (sig_len > 0 && sig_ptr.is_null()) || (roles_nul_len > 0 && roles_nul_ptr.is_null()) {
        return -1;
    }
    let (sk, r_col, s_col) = match group_key(gid) { Some(x) => x, None => return -1 };
    let st = &mut *handle;
    let n = st.count;
    if n > 0 && sum_u16_ptr.is_null() { return -1; }
    let eng_roles_raw = if roles_nul_len > 0 { slice::from_raw_parts(roles_nul_ptr, roles_nul_len) } else { &[] };
    let eng_roles = store::split_nul(eng_roles_raw);
    let n_eng = eng_roles.len();

    let existing_raw = if !st.derived_roles_nul.is_empty() {
        cm::decompress_optimal(&st.derived_roles_nul)
    } else {
        Vec::new()
    };
    let mut role_list: Vec<Vec<u8>> = if existing_raw.is_empty() {
        vec![Vec::new()]
    } else {
        store::split_nul(&existing_raw).into_iter().map(|s| s.to_vec()).collect()
    };
    let mut role_map: HashMap<Vec<u8>, u32> = HashMap::new();
    for (i, r) in role_list.iter().enumerate() {
        role_map.insert(r.clone(), i as u32);
    }
    let mut eng_to_local = Vec::with_capacity(n_eng);
    for &r in &eng_roles {
        let rv = r.to_vec();
        let id = match role_map.get(&rv) {
            Some(&id) => id,
            None => {
                let id = role_list.len() as u32;
                role_map.insert(rv.clone(), id);
                role_list.push(rv);
                id
            }
        };
        eng_to_local.push(id);
    }

    let sum_arr = if n > 0 { slice::from_raw_parts(sum_u16_ptr, n * 8) } else { &[] };
    let mut r_arr = vec![0u32; n];
    let mut s_arr = vec![SCORE_NONE; n];
    for i in 0..n {
        let j8 = 8 * i + grp_off;
        let eri = sum_arr[j8] as usize;
        if eri < n_eng {
            r_arr[i] = eng_to_local[eri];
            s_arr[i] = sum_arr[j8 + 1] as i16;
        } else {
            r_arr[i] = 0;
            s_arr[i] = 0;
        }
    }

    let mut joined = Vec::new();
    for (i, r) in role_list.iter().enumerate() {
        if i > 0 { joined.push(0); }
        joined.extend_from_slice(r);
    }
    st.derived_roles_nul = cm::compress_fast(&joined);
    st.derived_cols.insert(r_col.to_string(), cm::compress_fast(&store::pack_idx_arr(&r_arr, role_list.len())));
    st.derived_cols.insert(s_col.to_string(), cm::compress_fast(&store::pack_i16_transposed(&s_arr)));
    let sig_b = if sig_len > 0 { slice::from_raw_parts(sig_ptr, sig_len).to_vec() } else { Vec::new() };
    st.derived_sigs.insert(sk.to_string(), sig_b);
    st.release_stats_cache();
    st.release_clubs_cache();
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_set_derived_dwrs_direct(
    handle: *mut FmStore,
    gid: u8,
    sig_ptr: *const u8,
    sig_len: usize,
    roles_nul_ptr: *const u8,
    roles_nul_len: usize,
    r_idx_u32_ptr: *const u32,
    s_i16_ptr: *const i16,
) -> i32 {
    if handle.is_null() || gid == 0 || (sig_len > 0 && sig_ptr.is_null()) || (roles_nul_len > 0 && roles_nul_ptr.is_null()) {
        return -1;
    }
    let (sk, r_col, s_col) = match group_key(gid) { Some(x) => x, None => return -1 };
    let st = &mut *handle;
    let n = st.count;
    if n > 0 && (r_idx_u32_ptr.is_null() || s_i16_ptr.is_null()) { return -1; }
    let roles_raw = if roles_nul_len > 0 { slice::from_raw_parts(roles_nul_ptr, roles_nul_len) } else { &[] };
    let in_roles = store::split_nul(roles_raw);
    let n_in = in_roles.len();

    // Merge incoming role dictionary into existing derived_roles_nul so previously cached DWRS groups stay valid!
    let existing_raw = if !st.derived_roles_nul.is_empty() {
        cm::decompress_optimal(&st.derived_roles_nul)
    } else {
        Vec::new()
    };
    let mut role_list: Vec<Vec<u8>> = if existing_raw.is_empty() {
        vec![Vec::new()]
    } else {
        store::split_nul(&existing_raw).into_iter().map(|s| s.to_vec()).collect()
    };
    let mut role_map: HashMap<Vec<u8>, u32> = HashMap::new();
    for (i, r) in role_list.iter().enumerate() {
        role_map.insert(r.clone(), i as u32);
    }
    let mut in_to_local = Vec::with_capacity(n_in);
    for &r in &in_roles {
        let rv = r.to_vec();
        let id = match role_map.get(&rv) {
            Some(&id) => id,
            None => {
                let id = role_list.len() as u32;
                role_map.insert(rv.clone(), id);
                role_list.push(rv);
                id
            }
        };
        in_to_local.push(id);
    }

    let r_in = if n > 0 { slice::from_raw_parts(r_idx_u32_ptr, n) } else { &[] };
    let s_arr = if n > 0 { slice::from_raw_parts(s_i16_ptr, n) } else { &[] };
    let mut r_mapped = vec![0u32; n];
    for i in 0..n {
        let ri = r_in[i] as usize;
        r_mapped[i] = if ri < in_to_local.len() { in_to_local[ri] } else { 0 };
    }

    let mut joined = Vec::new();
    for (i, r) in role_list.iter().enumerate() {
        if i > 0 { joined.push(0); }
        joined.extend_from_slice(r);
    }
    st.derived_roles_nul = cm::compress_fast(&joined);
    st.derived_cols.insert(r_col.to_string(), cm::compress_fast(&store::pack_idx_arr(&r_mapped, role_list.len())));
    st.derived_cols.insert(s_col.to_string(), cm::compress_fast(&store::pack_i16_transposed(s_arr)));
    let sig_b = if sig_len > 0 { slice::from_raw_parts(sig_ptr, sig_len).to_vec() } else { Vec::new() };
    st.derived_sigs.insert(sk.to_string(), sig_b);
    st.release_stats_cache();
    st.release_clubs_cache();
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_update_season_stats(
    handle: *mut FmStore,
    suids: *const i64,
    caps: *const u16,
    apps: *const u16,
    goals: *const u16,
    assists: *const u16,
    avgr: *const i16,
    avgr_valid: *const u8,
    n_entries: usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &mut *handle;
    if n_entries == 0 { return 0; }
    if suids.is_null() || caps.is_null() || apps.is_null() || goals.is_null() || assists.is_null() || avgr.is_null() || avgr_valid.is_null() {
        return -1;
    }
    st.update_season_stats(
        slice::from_raw_parts(suids, n_entries),
        slice::from_raw_parts(caps, n_entries),
        slice::from_raw_parts(apps, n_entries),
        slice::from_raw_parts(goals, n_entries),
        slice::from_raw_parts(assists, n_entries),
        slice::from_raw_parts(avgr, n_entries),
        slice::from_raw_parts(avgr_valid, n_entries),
    );
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_find_uid(handle: *const FmStore, uid: i64) -> i64 {
    if handle.is_null() { return -1; }
    (*handle).find_uid(uid)
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_decode_col_i64(
    handle: *const FmStore,
    col_code: u32,
    sub_idx: u32,
    out_ptr: *mut i64,
    out_none_val: *mut i64,
    out_has_none: *mut u8,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    if st.count == 0 {
        if !out_has_none.is_null() {
            *out_has_none = 0;
        }
        if !out_none_val.is_null() {
            *out_none_val = 0;
        }
        return 0;
    }
    if out_ptr.is_null() { return -1; }
    match st.dec_col_i64_and_none(col_code, sub_idx) {
        Some((vals, none_opt)) if vals.len() == st.count => {
            let dst = slice::from_raw_parts_mut(out_ptr, st.count);
            dst.copy_from_slice(&vals);
            if !out_has_none.is_null() {
                *out_has_none = if none_opt.is_some() { 1 } else { 0 };
            }
            if !out_none_val.is_null() {
                *out_none_val = none_opt.unwrap_or(0);
            }
            0
        }
        _ => -2,
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_numeric(
    handle: *const FmStore,
    col_code: u32,
    sub_idx: u32,
    has_lo: u8,
    lo_f: f64,
    has_hi: u8,
    hi_f: f64,
    scale: f64,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return 0; }
    let st = &*handle;
    let mask = slice::from_raw_parts_mut(mask_ptr, st.count);
    if st.filter_numeric_range(col_code, sub_idx, has_lo != 0, lo_f, has_hi != 0, hi_f, scale, mask) { 1 } else { 0 }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_topk(
    handle: *const FmStore,
    col_code: u32,
    sub_idx: u32,
    mask_ptr: *const u8,
    k_need: usize,
    desc: u8,
    nulls_last: u8,
    out_idxs: *mut u32,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() || out_idxs.is_null() { return -1; }
    let st = &*handle;
    let mask = slice::from_raw_parts(mask_ptr, st.count);
    match st.topk_from_mask(col_code, sub_idx, mask, k_need, desc != 0, nulls_last != 0) {
        Some(res) => {
            let dst = slice::from_raw_parts_mut(out_idxs, res.len());
            dst.copy_from_slice(&res);
            res.len() as i32
        }
        None => -1,
    }
}

/// Fast native filter for scope + gender + free + rc + loan + foot + expiry + hg_club + pos_specs + skills + export_uids + search!
#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_scope_my_club(
    handle: *const FmStore,
    managed_uid: i64,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    if managed_uid == store::INT64_NONE || managed_uid < 0 {
        mask.fill(0);
        return 0;
    }
    let ci = st.dec_club_idxs();
    let cu = st.dec_club_uids();
    let lp = st.dec_loan_parent(None);
    let match_c: HashSet<u32> = cu.iter().enumerate().filter(|&(_, &u)| u == managed_uid).map(|(k, _)| k as u32).collect();
    for i in 0..n {
        if mask[i] != 0 && !match_c.contains(&ci[i]) && lp[i] != managed_uid {
            mask[i] = 0;
        }
    }
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_export_uids(
    handle: *const FmStore,
    uids_ptr: *const i64,
    n_uids: usize,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    let allowed: HashSet<i64> = if n_uids > 0 && !uids_ptr.is_null() {
        slice::from_raw_parts(uids_ptr, n_uids).iter().copied().collect()
    } else {
        HashSet::new()
    };
    let uids = st.dec_uids();
    for i in 0..n {
        if mask[i] != 0 && !allowed.contains(&uids[i]) {
            mask[i] = 0;
        }
    }
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_flags_adv(
    handle: *const FmStore,
    gender_mode: u8,     // 0=any, 1=exclude_women, 2=men, 3=women
    free_only: u8,       // 0/1
    rc_mode: u8,         // 0=any, 1=has, 2=none
    loan_mode: u8,       // 0=any, 1=exclude, 2=only
    has_managed: u8,
    managed_uid: i64,
    foot_mode: u8,       // 0=any, 1=left, 2=right, 3=both, 4=left_dom, 5=right_dom
    expiry_mode: u8,     // 0=none, 1=contract_only, 2=free_or
    cutoff_u16: u16,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    let fb = st.dec_flags();

    if gender_mode != 0 {
        for i in 0..n {
            if mask[i] != 0 {
                let g = (fb[i] >> FLAG_GENDER_SHIFT) & 3;
                let keep = match gender_mode {
                    1 => g != 2,
                    2 => g == 1,
                    3 => g == 2,
                    _ => true,
                };
                if !keep { mask[i] = 0; }
            }
        }
    }
    if free_only != 0 {
        for i in 0..n {
            if mask[i] != 0 && (fb[i] & FLAG_IS_FREE) == 0 { mask[i] = 0; }
        }
    }
    if rc_mode != 0 {
        let rcn = st.dec_rc_num(Some(&fb));
        for i in 0..n {
            if mask[i] != 0 {
                let has_rc = (fb[i] & FLAG_RC_NONE) == 0 && rcn[i] > 0;
                if (rc_mode == 1 && !has_rc) || (rc_mode == 2 && has_rc) {
                    mask[i] = 0;
                }
            }
        }
    }
    if loan_mode == 1 {
        if has_managed != 0 && managed_uid != store::INT64_NONE && managed_uid >= 0 {
            let ci = st.dec_club_idxs();
            let cu = st.dec_club_uids();
            let lp = st.dec_loan_parent(Some(&fb));
            let match_c: HashSet<u32> = cu.iter().enumerate().filter(|&(_, &u)| u == managed_uid).map(|(k, _)| k as u32).collect();
            for i in 0..n {
                if mask[i] != 0 && (fb[i] & FLAG_ON_LOAN) != 0 && !match_c.contains(&ci[i]) && lp[i] != managed_uid {
                    mask[i] = 0;
                }
            }
        } else {
            for i in 0..n {
                if mask[i] != 0 && (fb[i] & FLAG_ON_LOAN) != 0 { mask[i] = 0; }
            }
        }
    } else if loan_mode == 2 {
        for i in 0..n {
            if mask[i] != 0 && (fb[i] & FLAG_ON_LOAN) == 0 { mask[i] = 0; }
        }
    }
    if foot_mode != 0 {
        let (lf, rf) = st.dec_feet();
        for i in 0..n {
            if mask[i] != 0 {
                let keep = match foot_mode {
                    1 => lf[i] >= 15,
                    2 => rf[i] >= 15,
                    3 => lf[i] >= 15 && rf[i] >= 15,
                    4 => lf[i] > rf[i],
                    5 => rf[i] > lf[i],
                    _ => true,
                };
                if !keep { mask[i] = 0; }
            }
        }
    }
    if expiry_mode != 0 {
        let ce = st.dec_u16("contract_end");
        for i in 0..n {
            if mask[i] != 0 {
                let in_win = cutoff_u16 > 0 && ce[i] > 0 && ce[i] <= cutoff_u16;
                let is_fr = (fb[i] & FLAG_IS_FREE) != 0;
                let keep = if expiry_mode == 2 { is_fr || in_win } else { !is_fr && in_win };
                if !keep { mask[i] = 0; }
            }
        }
    }
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_hg_club(
    handle: *const FmStore,
    managed_uid: i64,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    if managed_uid == store::INT64_NONE || managed_uid < 0 {
        mask.fill(0);
        return 0;
    }
    if st.hgc_bin {
        let ci = st.dec_club_idxs();
        let cu = st.dec_club_uids();
        let mut match_toks: HashSet<u32> = cu.iter().enumerate().filter(|&(_, &u)| u == managed_uid).map(|(k, _)| k as u32).collect();
        let match_c = match_toks.clone();
        if st.hgc_ext_n > 0 {
            let ext_u = store::unpack_delta_varint(&cm::decompress_optimal(st.cols.get("hgc_ext_uids").map(|v| v.as_slice()).unwrap_or(&[])), st.hgc_ext_n as usize);
            for (j, &eu) in ext_u.iter().enumerate() {
                if eu == managed_uid { match_toks.insert((st.club_count + j) as u32); }
            }
        }
        let modes = cm::decompress_optimal(st.cols.get("hgc_modes").map(|v| v.as_slice()).unwrap_or(&[]));
        let hids = st.dec_hgc_ids();
        let mut off = 0usize;
        for i in 0..n {
            let md = modes.get(i).copied().unwrap_or(0);
            if md == 0 {
                mask[i] = 0;
            } else if md == 1 {
                if mask[i] != 0 && !match_c.contains(&ci[i]) { mask[i] = 0; }
            } else {
                let cnt = (md - 1) as usize;
                if mask[i] != 0 {
                    let mut hit = false;
                    for k in 0..cnt {
                        if let Some(&hid) = hids.get(off.saturating_add(k)) {
                            if match_toks.contains(&hid) {
                                hit = true;
                                break;
                            }
                        }
                    }
                    if !hit { mask[i] = 0; }
                }
                off = off.saturating_add(cnt);
            }
        }
    } else {
        let hi = store::unpack_idx_arr(&cm::decompress_optimal(st.cols.get("hg_club_uids").map(|v| v.as_slice()).unwrap_or(&[])), n);
        let raw = st.dec_dict("hg_club_uids");
        let needle = format!(",{managed_uid},");
        let good: HashSet<u32> = store::split_nul(&raw)
            .iter()
            .enumerate()
            .filter(|&(_, s)| format!(",{},", String::from_utf8_lossy(s)).contains(&needle))
            .map(|(k, _)| k as u32)
            .collect();
        for i in 0..n {
            if mask[i] != 0 && !good.contains(&hi[i]) { mask[i] = 0; }
        }
    }
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_pos_group(
    handle: *const FmStore,
    pos_idxs: *const u8,
    min_vals: *const u8,
    n_specs: usize,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    if n_specs == 0 {
        mask.fill(0);
        return 0;
    }
    if pos_idxs.is_null() || min_vals.is_null() { return -1; }
    let pidxs = slice::from_raw_parts(pos_idxs, n_specs);
    let mvs = slice::from_raw_parts(min_vals, n_specs);
    let pcols = st.dec_all_pos();
    for i in 0..n {
        if mask[i] != 0 {
            let mut ok = false;
            for s in 0..n_specs {
                let pk = pidxs[s] as usize;
                if pk < 14 && pcols[pk][i] >= mvs[s] {
                    ok = true;
                    break;
                }
            }
            if !ok { mask[i] = 0; }
        }
    }
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_skills(
    handle: *const FmStore,
    sids: *const u8,
    n_sids: usize,
    any_mode: u8,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() || n_sids == 0 { return 0; }
    if sids.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    let req = slice::from_raw_parts(sids, n_sids);
    let sk_all = st.dec_skills_all(None, None, None);
    for i in 0..n {
        if mask[i] == 0 { continue; }
        match &sk_all[i] {
            None => mask[i] = 0,
            Some(chunk) => {
                let ok = if any_mode != 0 {
                    req.iter().any(|t| chunk.contains(t))
                } else {
                    req.iter().all(|t| chunk.contains(t))
                };
                if !ok { mask[i] = 0; }
            }
        }
    }
    0
}

/// Zero-allocation ASCII-fast + Latin/Turkish/Slavic/Nordic diacritic-folding lowercaser.
/// Makes "mbappe" match "Kylian Mbappé", "guler" match "Arda Güler", "modric" match "Modrić", etc.
#[inline]
fn fold_search_bytes(src: &[u8], dst: &mut Vec<u8>) {
    if src.iter().all(|&b| b < 0x80) {
        dst.reserve(src.len());
        for &b in src {
            dst.push(b.to_ascii_lowercase());
        }
        return;
    }
    let s = String::from_utf8_lossy(src);
    dst.reserve(src.len());
    for ch in s.chars() {
        if ch.is_ascii() {
            dst.push((ch as u8).to_ascii_lowercase());
            continue;
        }
        match ch {
            'À' | 'Á' | 'Â' | 'Ã' | 'Ä' | 'Å' | 'à' | 'á' | 'â' | 'ã' | 'ä' | 'å'
            | 'Ā' | 'ā' | 'Ă' | 'ă' | 'Ą' | 'ą' => dst.push(b'a'),
            'Æ' | 'æ' => dst.extend_from_slice(b"ae"),
            'Ç' | 'ç' | 'Ć' | 'ć' | 'Ĉ' | 'ĉ' | 'Ċ' | 'ċ' | 'Č' | 'č' => dst.push(b'c'),
            'Ð' | 'ð' | 'Ď' | 'ď' | 'Đ' | 'đ' => dst.push(b'd'),
            'È' | 'É' | 'Ê' | 'Ë' | 'è' | 'é' | 'ê' | 'ë'
            | 'Ē' | 'ē' | 'Ĕ' | 'ĕ' | 'Ė' | 'ė' | 'Ę' | 'ę' | 'Ě' | 'ě' => dst.push(b'e'),
            'Ĝ' | 'ĝ' | 'Ğ' | 'ğ' | 'Ġ' | 'ġ' | 'Ģ' | 'ģ' => dst.push(b'g'),
            'Ĥ' | 'ĥ' | 'Ħ' | 'ħ' => dst.push(b'h'),
            'Ì' | 'Í' | 'Î' | 'Ï' | 'ì' | 'í' | 'î' | 'ï'
            | 'Ĩ' | 'ĩ' | 'Ī' | 'ī' | 'Ĭ' | 'ĭ' | 'Į' | 'į' | 'İ' | 'ı' => dst.push(b'i'),
            'Ĵ' | 'ĵ' => dst.push(b'j'),
            'Ķ' | 'ķ' | 'ĸ' => dst.push(b'k'),
            'Ĺ' | 'ĺ' | 'Ļ' | 'ļ' | 'Ľ' | 'ľ' | 'Ŀ' | 'ŀ' | 'Ł' | 'ł' => dst.push(b'l'),
            'Ñ' | 'ñ' | 'Ń' | 'ń' | 'Ņ' | 'ņ' | 'Ň' | 'ň' => dst.push(b'n'),
            'Ò' | 'Ó' | 'Ô' | 'Õ' | 'Ö' | 'Ø' | 'ò' | 'ó' | 'ô' | 'õ' | 'ö' | 'ø'
            | 'Ō' | 'ō' | 'Ŏ' | 'ŏ' | 'Ő' | 'ő' => dst.push(b'o'),
            'Œ' | 'œ' => dst.extend_from_slice(b"oe"),
            'Ŕ' | 'ŕ' | 'Ŗ' | 'ŗ' | 'Ř' | 'ř' => dst.push(b'r'),
            'Ś' | 'ś' | 'Ŝ' | 'ŝ' | 'Ş' | 'ş' | 'Š' | 'š' | 'Ș' | 'ș' => dst.push(b's'),
            'ß' | 'ẞ' => dst.extend_from_slice(b"ss"),
            '\u{0300}'..='\u{036F}' => {}
            'Ţ' | 'ţ' | 'Ť' | 'ť' | 'Ŧ' | 'ŧ' | 'Ț' | 'ț' => dst.push(b't'),
            'Ù' | 'Ú' | 'Û' | 'Ü' | 'ù' | 'ú' | 'û' | 'ü'
            | 'Ũ' | 'ũ' | 'Ū' | 'ū' | 'Ŭ' | 'ŭ' | 'Ů' | 'ů' | 'Ű' | 'ű' | 'Ų' | 'ų' => dst.push(b'u'),
            'Ŵ' | 'ŵ' => dst.push(b'w'),
            'Ý' | 'ý' | 'ÿ' | 'Ŷ' | 'ŷ' | 'Ÿ' => dst.push(b'y'),
            'Ź' | 'ź' | 'Ż' | 'ż' | 'Ž' | 'ž' => dst.push(b'z'),
            'Þ' | 'þ' => dst.extend_from_slice(b"th"),
            _ => {
                for lc in ch.to_lowercase() {
                    let mut b = [0u8; 4];
                    dst.extend_from_slice(lc.encode_utf8(&mut b).as_bytes());
                }
            }
        }
    }
}

#[inline(always)]
fn contains_subslice(hay: &[u8], needle: &[u8]) -> bool {
    let nlen = needle.len();
    if nlen == 0 { return true; }
    if nlen > hay.len() { return false; }
    let first = needle[0];
    if nlen == 1 {
        return hay.contains(&first);
    }
    let last_idx = hay.len() - nlen;
    let mut i = 0usize;
    while i <= last_idx {
        if hay[i] == first && &hay[i + 1..i + nlen] == &needle[1..] {
            return true;
        }
        i += 1;
    }
    false
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_search(
    handle: *const FmStore,
    needle_ptr: *const u8,
    needle_len: usize,
    also_club_uid: u8,
    has_uid: u8,
    uid_val: i64,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() || needle_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    let mut needle_f = Vec::with_capacity(needle_len);
    fold_search_bytes(slice::from_raw_parts(needle_ptr, needle_len), &mut needle_f);
    if needle_f.is_empty() {
        return 0;
    }

    let mut scratch = Vec::with_capacity(64);
    let good_clubs: HashSet<u32> = if also_club_uid != 0 {
        let cn = st.dec_dict("club_names");
        store::split_nul(&cn)
            .iter()
            .enumerate()
            .filter(|&(_, s)| {
                scratch.clear();
                fold_search_bytes(s, &mut scratch);
                contains_subslice(&scratch, &needle_f)
            })
            .map(|(k, _)| k as u32)
            .collect()
    } else {
        HashSet::new()
    };
    let ci = if also_club_uid != 0 && !good_clubs.is_empty() { st.dec_club_idxs() } else { Vec::new() };
    let uids = if also_club_uid != 0 && has_uid != 0 { st.dec_uids() } else { Vec::new() };

    let (nf_raw, nr_raw) = std::thread::scope(|s| {
        let h = s.spawn(|| st.dec_name_rest());
        let nf = st.dec_name_first();
        (nf, h.join().unwrap())
    });
    let nf_sp = store::split_nul(&nf_raw);
    let nr_sp = store::split_nul(&nr_raw);

    let mut folded = Vec::with_capacity(64);
    let check_ci = !ci.is_empty();
    let check_uid = !uids.is_empty();
    for i in 0..n {
        if mask[i] == 0 { continue; }
        if check_ci && good_clubs.contains(&ci[i]) {
            continue;
        }
        if check_uid && uids[i] == uid_val {
            continue;
        }
        folded.clear();
        fold_search_bytes(nf_sp.get(i).copied().unwrap_or(b""), &mut folded);
        fold_search_bytes(nr_sp.get(i).copied().unwrap_or(b""), &mut folded);
        if !contains_subslice(&folded, &needle_f) {
            mask[i] = 0;
        }
    }
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_predecode_begin(handle: *const FmStore) -> *mut PredecodedExport {
    if handle.is_null() { return std::ptr::null_mut(); }
    Box::into_raw(Box::new((*handle).predecode_all()))
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_predecode_end(pre: *mut PredecodedExport) {
    if !pre.is_null() {
        let _ = Box::from_raw(pre);
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_hydrate_rows(
    handle: *const FmStore,
    pre: *const PredecodedExport,
    idxs_ptr: *const u32,
    n_idxs: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let idxs = if n_idxs == 0 || idxs_ptr.is_null() { &[] } else { slice::from_raw_parts(idxs_ptr, n_idxs) };
    let pre_ref = if pre.is_null() { None } else { Some(&*pre) };
    let buf = st.hydrate_packed(idxs, pre_ref);
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_hydrate_rows_ex(
    handle: *const FmStore,
    pre: *const PredecodedExport,
    idxs_ptr: *const u32,
    n_idxs: usize,
    need_full_dag: u8,
    need_skills: u8,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let idxs = if n_idxs == 0 || idxs_ptr.is_null() { &[] } else { slice::from_raw_parts(idxs_ptr, n_idxs) };
    let pre_ref = if pre.is_null() { None } else { Some(&*pre) };
    let buf = st.hydrate_packed_ex(idxs, pre_ref, need_full_dag != 0, need_skills != 0);
    return_owned_vec(buf, out_ptr, out_len);
    0
}

/// Filter mask by an explicit set of allowed dictionary indices for col_code (36=club, 37=nation_ids, 39=hg_nation, 40=squad_status).
/// invert=1 keeps rows NOT in the allowed set (for non_eu).
#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_idx_set(
    handle: *const FmStore,
    col_code: u32,
    allowed_ptr: *const u32,
    n_allowed: usize,
    invert: u8,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    let allowed: HashSet<u32> = if n_allowed > 0 && !allowed_ptr.is_null() {
        slice::from_raw_parts(allowed_ptr, n_allowed).iter().copied().collect()
    } else {
        HashSet::new()
    };
    let col: Vec<u32> = match col_code {
        36 => st.dec_club_idxs(),
        37 => st.dec_nation_idxs(),
        39 => store::unpack_idx_arr(&cm::decompress_optimal(st.cols.get("hg_nation_ids").map(|v| v.as_slice()).unwrap_or(&[])), n),
        40 => store::unpack_idx_arr(&cm::decompress_optimal(st.cols.get("squad_status").map(|v| v.as_slice()).unwrap_or(&[])), n),
        _ => return -2,
    };
    if invert != 0 {
        for i in 0..n {
            if mask[i] != 0 && allowed.contains(&col[i]) { mask[i] = 0; }
        }
    } else {
        for i in 0..n {
            if mask[i] != 0 && !allowed.contains(&col[i]) { mask[i] = 0; }
        }
    }
    0
}

/// Filter mask for hg_mode == "nation" (handles '=' primary-nation expansion strictly inside Rust!).
#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_hg_nation(
    handle: *const FmStore,
    good_h_ptr: *const u32,
    n_good_h: usize,
    eq_idx: i32,
    prim_good_ptr: *const u32,
    n_prim_good: usize,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    let good_h: HashSet<u32> = if n_good_h > 0 && !good_h_ptr.is_null() {
        slice::from_raw_parts(good_h_ptr, n_good_h).iter().copied().collect()
    } else { HashSet::new() };
    let hgn = store::unpack_idx_arr(&cm::decompress_optimal(st.cols.get("hg_nation_ids").map(|v| v.as_slice()).unwrap_or(&[])), n);
    if eq_idx >= 0 {
        let eq_u = eq_idx as u32;
        let prim_good: HashSet<u32> = if n_prim_good > 0 && !prim_good_ptr.is_null() {
            slice::from_raw_parts(prim_good_ptr, n_prim_good).iter().copied().collect()
        } else { HashSet::new() };
        let ni = st.dec_nation_idxs();
        for i in 0..n {
            if mask[i] != 0 {
                let hi = hgn[i];
                if !good_h.contains(&hi) && !(hi == eq_u && prim_good.contains(&ni[i])) {
                    mask[i] = 0;
                }
            }
        }
    } else {
        for i in 0..n {
            if mask[i] != 0 && !good_h.contains(&hgn[i]) { mask[i] = 0; }
        }
    }
    0
}

/// Filter mask for ISO date text substring (col_code: 9=birth_date, 10=contract_end).
#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_date_text(
    handle: *const FmStore,
    col_code: u32,
    needle_ptr: *const u8,
    needle_len: usize,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() || needle_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    let Ok(needle) = std::str::from_utf8(slice::from_raw_parts(needle_ptr, needle_len)) else {
        return -1;
    };
    let col = match col_code {
        9 => st.dec_birth_date(None),
        10 => st.dec_u16("contract_end"),
        _ => return -2,
    };
    for i in 0..n {
        if mask[i] != 0 {
            let v = col[i];
            if v == 0 {
                if !needle.is_empty() { mask[i] = 0; }
            } else {
                let (y, m, d) = store::u16_to_ymd(v);
                let s = format!("{y:04}-{m:02}-{d:02}");
                if !s.contains(needle) { mask[i] = 0; }
            }
        }
    }
    0
}

/// Filter mask for on_loan text filter (want_loan: 1=yes, 0=no).
#[no_mangle]
pub unsafe extern "C" fn fm_cs_filter_on_loan_flag(
    handle: *const FmStore,
    want_loan: u8,
    mask_ptr: *mut u8,
) -> i32 {
    if handle.is_null() || mask_ptr.is_null() { return -1; }
    let st = &*handle;
    let n = st.count;
    let mask = slice::from_raw_parts_mut(mask_ptr, n);
    let fb = st.dec_flags();
    for i in 0..n {
        if mask[i] != 0 {
            let on_l = (fb[i] & FLAG_ON_LOAN) != 0;
            if (want_loan != 0 && !on_l) || (want_loan == 0 && on_l) {
                mask[i] = 0;
            }
        }
    }
    0
}

/// Helper: pick raw UTF-8 names for arbitrary indices (for rare name-sort fallback)
#[no_mangle]
pub unsafe extern "C" fn fm_cs_pick_names_nul(
    handle: *const FmStore,
    idxs_ptr: *const u32,
    n_idxs: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let idxs = if n_idxs == 0 || idxs_ptr.is_null() { &[] } else { slice::from_raw_parts(idxs_ptr, n_idxs) };
    let nf_raw = st.dec_name_first();
    let nr_raw = st.dec_name_rest();
    let nf_sp = store::split_nul(&nf_raw);
    let nr_sp = store::split_nul(&nr_raw);
    let mut out = Vec::with_capacity(n_idxs * 16);
    for (j, &idx) in idxs.iter().enumerate() {
        if j > 0 { out.push(0); }
        let i = idx as usize;
        out.extend_from_slice(nf_sp.get(i).copied().unwrap_or(b""));
        out.extend_from_slice(nr_sp.get(i).copied().unwrap_or(b""));
    }
    return_owned_vec(out, out_ptr, out_len);
    0
}

// ============================================================================
// Native Parallel Full Season-Stats Decoder & Zero-Dict Analytics C-ABI
// ============================================================================

#[no_mangle]
pub unsafe extern "C" fn fm_cs_attach_stats_frame(
    handle: *mut FmStore,
    body_ptr: *const u8,
    body_len: usize,
    layout_ptr: *const u8,
    layout_len: usize,
    pidx_ptr: *const u32,
    uid_ptr: *const i64,
    n_map: usize,
) -> i32 {
    if handle.is_null() || body_ptr.is_null() || layout_ptr.is_null() || (n_map > 0 && (pidx_ptr.is_null() || uid_ptr.is_null())) {
        return -1;
    }
    let st = &mut *handle;
    let body = slice::from_raw_parts(body_ptr, body_len);
    let layout = slice::from_raw_parts(layout_ptr, layout_len);
    let pidxs = if n_map > 0 { slice::from_raw_parts(pidx_ptr, n_map) } else { &[] };
    let uids = if n_map > 0 { slice::from_raw_parts(uid_ptr, n_map) } else { &[] };
    match stats::decode_frame_into_stats_block(st, body, layout, pidxs, uids) {
        Ok(blk) => {
            let act = blk.active_count as i32;
            st.stats_block = Some(blk);
            st.release_stats_cache();
            act
        }
        Err(_) => -2,
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_attach_stats_raw(
    handle: *mut FmStore,
    uids_ptr: *const i64,
    fields_ptr: *const u16,
    m_rows: usize,
    rating_scale: u16,
) -> i32 {
    if handle.is_null() {
        return -1;
    }
    if m_rows > 0 && (uids_ptr.is_null() || fields_ptr.is_null()) {
        return -1;
    }
    let Some(total_fields) = m_rows.checked_mul(stats::RAW_FIELD_COUNT) else {
        return -1;
    };
    let st = &mut *handle;
    let uids = if m_rows > 0 { slice::from_raw_parts(uids_ptr, m_rows) } else { &[] };
    let fields = if m_rows > 0 { slice::from_raw_parts(fields_ptr, total_fields) } else { &[] };
    let blk = stats::build_stats_block_from_raw(st, uids, fields, rating_scale);
    let act = blk.active_count as i32;
    st.stats_block = Some(blk);
    st.release_stats_cache();
    act
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_meta(
    handle: *const FmStore,
    out_active: *mut u32,
    out_mem_bytes: *mut u64,
) -> u8 {
    if handle.is_null() {
        return 0;
    }
    let st = &*handle;
    if let Some(ref sb) = st.stats_block {
        if !out_active.is_null() { *out_active = sb.active_count as u32; }
        if !out_mem_bytes.is_null() { *out_mem_bytes = sb.memory_bytes(); }
        if sb.active_count > 0 { 1 } else { 0 }
    } else {
        if !out_active.is_null() { *out_active = 0; }
        if !out_mem_bytes.is_null() { *out_mem_bytes = 0; }
        0
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_release_cache(handle: *const FmStore) {
    if !handle.is_null() {
        (*handle).release_stats_cache();
        compact_os_heap();
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_query_table(
    handle: *const FmStore,
    min_mins: u32,
    sl_uids_ptr: *const u32,
    sl_len: usize,
    sl_only: u8,
    pos_mask_filter: u16,
    query_ptr: *const u8,
    query_len: usize,
    stat_ids_ptr: *const u8,
    n_cols: usize,
    sort_col: i32,
    sort_desc: u8,
    vs_same_pos: u8,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let cache = st.get_or_build_stats_cache();
    let sl = if sl_len > 0 && !sl_uids_ptr.is_null() { slice::from_raw_parts(sl_uids_ptr, sl_len) } else { &[] };
    let q = if query_len > 0 && !query_ptr.is_null() { slice::from_raw_parts(query_ptr, query_len) } else { &[] };
    let sids = if n_cols > 0 && !stat_ids_ptr.is_null() { slice::from_raw_parts(stat_ids_ptr, n_cols) } else { &[] };
    let desc_flag = (sort_desc & 1) != 0;
    let by_pct = (sort_desc & 2) != 0;
    let buf = stats::query_table_packed(
        &cache, min_mins, sl, sl_only != 0, pos_mask_filter, q, sids, sort_col, desc_flag, by_pct, vs_same_pos != 0, None,
    );
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_query_table_ex(
    handle: *const FmStore,
    min_mins: u32,
    sl_uids_ptr: *const u32,
    sl_len: usize,
    sl_only: u8,
    pos_mask_filter: u16,
    query_ptr: *const u8,
    query_len: usize,
    stat_ids_ptr: *const u8,
    n_cols: usize,
    sort_col: i32,
    sort_desc: u8,
    vs_same_pos: u8,
    has_allowed: u8,
    allowed_uids_ptr: *const u32,
    allowed_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let cache = st.get_or_build_stats_cache();
    let sl = if sl_len > 0 && !sl_uids_ptr.is_null() { slice::from_raw_parts(sl_uids_ptr, sl_len) } else { &[] };
    let q = if query_len > 0 && !query_ptr.is_null() { slice::from_raw_parts(query_ptr, query_len) } else { &[] };
    let sids = if n_cols > 0 && !stat_ids_ptr.is_null() { slice::from_raw_parts(stat_ids_ptr, n_cols) } else { &[] };
    let allowed: Option<&[u32]> = if has_allowed != 0 {
        if allowed_len > 0 && !allowed_uids_ptr.is_null() {
            Some(slice::from_raw_parts(allowed_uids_ptr, allowed_len))
        } else {
            Some(&[])
        }
    } else {
        None
    };
    let desc_flag = (sort_desc & 1) != 0;
    let by_pct = (sort_desc & 2) != 0;
    let buf = stats::query_table_packed(
        &cache, min_mins, sl, sl_only != 0, pos_mask_filter, q, sids, sort_col, desc_flag, by_pct, vs_same_pos != 0, allowed,
    );
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_scatter(
    handle: *const FmStore,
    min_mins: u32,
    sl_uids_ptr: *const u32,
    sl_len: usize,
    sl_only: u8,
    pos_mask_filter: u16,
    query_ptr: *const u8,
    query_len: usize,
    x_stat: u8,
    y_stat: u8,
    has_xmin: u8, xmin_ov: f32,
    has_xmax: u8, xmax_ov: f32,
    has_ymin: u8, ymin_ov: f32,
    has_ymax: u8, ymax_ov: f32,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let cache = st.get_or_build_stats_cache();
    let sl = if sl_len > 0 && !sl_uids_ptr.is_null() { slice::from_raw_parts(sl_uids_ptr, sl_len) } else { &[] };
    let q = if query_len > 0 && !query_ptr.is_null() { slice::from_raw_parts(query_ptr, query_len) } else { &[] };
    let buf = stats::query_scatter_packed(
        &cache, min_mins, sl, sl_only != 0, pos_mask_filter, q, x_stat, y_stat,
        has_xmin != 0, xmin_ov, has_xmax != 0, xmax_ov, has_ymin != 0, ymin_ov, has_ymax != 0, ymax_ov, None,
    );
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_scatter_ex(
    handle: *const FmStore,
    min_mins: u32,
    sl_uids_ptr: *const u32,
    sl_len: usize,
    sl_only: u8,
    pos_mask_filter: u16,
    query_ptr: *const u8,
    query_len: usize,
    x_stat: u8,
    y_stat: u8,
    has_xmin: u8, xmin_ov: f32,
    has_xmax: u8, xmax_ov: f32,
    has_ymin: u8, ymin_ov: f32,
    has_ymax: u8, ymax_ov: f32,
    has_allowed: u8,
    allowed_uids_ptr: *const u32,
    allowed_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let cache = st.get_or_build_stats_cache();
    let sl = if sl_len > 0 && !sl_uids_ptr.is_null() { slice::from_raw_parts(sl_uids_ptr, sl_len) } else { &[] };
    let q = if query_len > 0 && !query_ptr.is_null() { slice::from_raw_parts(query_ptr, query_len) } else { &[] };
    let allowed: Option<&[u32]> = if has_allowed != 0 {
        if allowed_len > 0 && !allowed_uids_ptr.is_null() {
            Some(slice::from_raw_parts(allowed_uids_ptr, allowed_len))
        } else {
            Some(&[])
        }
    } else {
        None
    };
    let buf = stats::query_scatter_packed(
        &cache, min_mins, sl, sl_only != 0, pos_mask_filter, q, x_stat, y_stat,
        has_xmin != 0, xmin_ov, has_xmax != 0, xmax_ov, has_ymin != 0, ymin_ov, has_ymax != 0, ymax_ov, allowed,
    );
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_player_brief(
    handle: *const FmStore,
    uid: u32,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let cache = st.get_or_build_stats_cache();
    let buf = stats::query_player_brief_packed(&cache, uid);
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_player_modal(
    handle: *const FmStore,
    uid1: u32,
    uid2: u32,
    cohort_mode: u8,
    sl_uids_ptr: *const u32,
    sl_len: usize,
    bench_ids_ptr: *const u8,
    n_bench: usize,
    radar_ids_ptr: *const u8,
    n_radar: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let cache = st.get_or_build_stats_cache();
    let sl = if sl_len > 0 && !sl_uids_ptr.is_null() { slice::from_raw_parts(sl_uids_ptr, sl_len) } else { &[] };
    let bids = if n_bench > 0 && !bench_ids_ptr.is_null() { slice::from_raw_parts(bench_ids_ptr, n_bench) } else { &[] };
    let rids = if n_radar > 0 && !radar_ids_ptr.is_null() { slice::from_raw_parts(radar_ids_ptr, n_radar) } else { &[] };
    let buf = stats::query_player_modal_packed(st, &cache, uid1, uid2, cohort_mode, sl, bids, rids);
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_stats_search_compare(
    handle: *const FmStore,
    query_ptr: *const u8,
    query_len: usize,
    prefer_bucket: u8,
    sl_uids_ptr: *const u32,
    sl_len: usize,
    exclude_uid: u32,
    limit: u32,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() { return -1; }
    let st = &*handle;
    let cache = st.get_or_build_stats_cache();
    let sl = if sl_len > 0 && !sl_uids_ptr.is_null() { slice::from_raw_parts(sl_uids_ptr, sl_len) } else { &[] };
    let q = if query_len > 0 && !query_ptr.is_null() { slice::from_raw_parts(query_ptr, query_len) } else { &[] };
    let buf = stats::search_compare_packed(&cache, q, prefer_bucket, sl, exclude_uid, limit as usize);
    return_owned_vec(buf, out_ptr, out_len);
    0
}

// ============================================================================
// Native Parallel Club Manager Scanner & Zero-Dict Clubs Analytics C-ABI
// ============================================================================

#[no_mangle]
pub unsafe extern "C" fn fm_cs_scan_club_managers(
    game_db_ptr: *const u8,
    game_db_len: usize,
    team_ids_ptr: *const u32,
    team_club_uids_ptr: *const u32,
    team_slots_ptr: *const u8,
    n_teams: usize,
    club_spans_ptr: *const u32,
    n_span_u32: usize,
    player_pidxs_ptr: *const u32,
    n_pidxs: usize,
    layout_ptr: *const u8,
    layout_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if game_db_ptr.is_null() || layout_ptr.is_null() {
        return -1;
    }
    let db = slice::from_raw_parts(game_db_ptr, game_db_len);
    let tids = if n_teams > 0 && !team_ids_ptr.is_null() { slice::from_raw_parts(team_ids_ptr, n_teams) } else { &[] };
    let tcuids = if n_teams > 0 && !team_club_uids_ptr.is_null() { slice::from_raw_parts(team_club_uids_ptr, n_teams) } else { &[] };
    let tslots = if n_teams > 0 && !team_slots_ptr.is_null() { slice::from_raw_parts(team_slots_ptr, n_teams) } else { &[] };
    let spans = if n_span_u32 > 0 && !club_spans_ptr.is_null() { slice::from_raw_parts(club_spans_ptr, n_span_u32) } else { &[] };
    let pidxs = if n_pidxs > 0 && !player_pidxs_ptr.is_null() { slice::from_raw_parts(player_pidxs_ptr, n_pidxs) } else { &[] };
    let lay = slice::from_raw_parts(layout_ptr, layout_len);
    let buf = clubs::scan_club_managers(db, tids, tcuids, tslots, spans, pidxs, lay);
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_scan_club_colors(
    game_db_ptr: *const u8,
    game_db_len: usize,
    club_count: u32,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if game_db_ptr.is_null() {
        return -1;
    }
    let db = slice::from_raw_parts(game_db_ptr, game_db_len);
    let buf = clubs::scan_club_colors(db, club_count);
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_set_club_colors(
    handle: *const FmStore,
    blob_ptr: *const u8,
    blob_len: usize,
) -> i32 {
    if handle.is_null() {
        return -1;
    }
    let st = &*handle;
    let blob = if blob_len > 0 && !blob_ptr.is_null() {
        slice::from_raw_parts(blob_ptr, blob_len)
    } else {
        &[]
    };
    st.set_club_colors_blob(blob);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_get_club_colors(
    handle: *const FmStore,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() {
        return -1;
    }
    let st = &*handle;
    let buf = st.get_club_colors_raw();
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_clubs_attach_meta(
    handle: *const FmStore,
    blob_ptr: *const u8,
    blob_len: usize,
) -> i32 {
    if handle.is_null() || blob_ptr.is_null() {
        return -1;
    }
    let st = &*handle;
    let blob = slice::from_raw_parts(blob_ptr, blob_len);
    match clubs::ClubMetaBlock::parse(blob) {
        Ok(mb) => {
            let cnt = mb.entries.len() as i32;
            drop(mb);
            st.set_clubs_meta_blob(blob);
            cnt
        }
        Err(_) => -2,
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_clubs_has_meta(handle: *const FmStore) -> u8 {
    if handle.is_null() {
        return 0;
    }
    if (*handle).has_clubs_meta() { 1 } else { 0 }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_clubs_release_cache(handle: *const FmStore) {
    if !handle.is_null() {
        (*handle).release_clubs_cache();
        compact_os_heap();
    }
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_clubs_query(
    handle: *const FmStore,
    query_ptr: *const u8,
    query_len: usize,
    nation_id_filter: i32,
    league_ptr: *const u8,
    league_len: usize,
    gender_filter: i8,
    min_squad: u32,
    loaded_only: u8,
    has_manager_only: u8,
    sort_col: u8,
    sort_desc: u8,
    privacy_flags: u8,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() {
        return -1;
    }
    let st = &*handle;
    let cache = st.get_or_build_clubs_cache();
    let q = if query_len > 0 && !query_ptr.is_null() { slice::from_raw_parts(query_ptr, query_len) } else { &[] };
    let lg = if league_len > 0 && !league_ptr.is_null() { slice::from_raw_parts(league_ptr, league_len) } else { &[] };
    let buf = clubs::query_clubs_packed(
        &cache,
        q,
        nation_id_filter,
        lg,
        gender_filter,
        min_squad,
        loaded_only != 0,
        has_manager_only != 0,
        sort_col,
        sort_desc != 0,
        privacy_flags,
    );
    return_owned_vec(buf, out_ptr, out_len);
    0
}

#[no_mangle]
pub unsafe extern "C" fn fm_cs_clubs_facets(
    handle: *const FmStore,
    gender_filter: i8,
    min_squad: u32,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    if handle.is_null() {
        return -1;
    }
    let st = &*handle;
    let cache = st.get_or_build_clubs_cache();
    let buf = clubs::query_clubs_facets_packed(&cache, gender_filter, min_squad);
    return_owned_vec(buf, out_ptr, out_len);
    0
}
