// Complete Resident FmStore (FMCS08) — 100% Rust heap ownership, zero pymalloc bloat!
// Includes: FMCS08 encode/wire/decode, 8-regime OMP-12 DAG, POS(14) chain rANS,
// 4-way rANS / Top-31 Order-1 rANS / LZ77+rANS + Frequent-Dict Front-Coded names,
// native parallel slab build, native filter/top-K, and parallel selective hydration.

use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};
use std::sync::{Arc, Mutex};

use crate::clubs::{ClubMetaBlock, ClubsCache};
use crate::cm;
use crate::dag;
use crate::rans;
use crate::stats::{CompactStatsBlock, StatsSoaCache};

pub const WIRE_MAGIC: &[u8; 6] = b"FMCS09";
pub const WIRE_MAGIC_V8: &[u8; 6] = b"FMCS08";

pub const INT64_NONE: i64 = -(1i64 << 62);
pub const INT32_NONE: i32 = i32::MIN;
pub const INT16_NONE: i16 = i16::MIN;
pub const INT8_NONE: i8 = i8::MIN;
pub const SCORE_NONE: i16 = i16::MIN;
pub const DEV_NONE: i16 = i16::MIN;

pub const FLAG_IS_FREE: u8 = 1 << 0;
pub const FLAG_GENDER_SHIFT: u8 = 1;
pub const FLAG_ON_LOAN: u8 = 1 << 3;
pub const FLAG_PERS_KNOWN: u8 = 1 << 4;
pub const FLAG_SKILLS_NONE: u8 = 1 << 5;
pub const FLAG_RC_NONE: u8 = 1 << 6;
pub const FLAG_AVGR_NONE: u8 = 1 << 7;

pub const ATTR_VEC_LEN: usize = 54;
pub const N_PERS: usize = 16;

// Candidate attr indices for 8 of the 16 personality columns (0-byte aliases when bit-exact!)
// Order matches Python _PERS_COLS:
// 0:prof, 1:amb, 2:pres, 3:det, 4:work_rate, 5:nat_fit, 6:inj, 7:cons, 8:imp_m,
// 9:loyalty, 10:adaptability, 11:sportsmanship, 12:temperament, 13:controversy, 14:versatility, 15:dirtiness
pub const PERS_ATTR_CAND: [i8; N_PERS] = [
    50, -1, 49, 14, 39, 42, -1, 47, 48, -1, -1, 51, -1, -1, -1, -1,
];

// Fast-queried attr indices placed early in DAG order (Pace=34? passed from Python, fallback defaults below)
pub const POS_CHAIN: [(usize, &[usize]); 14] = [
    (0, &[]),
    (2, &[0]),
    (1, &[0, 2]),
    (3, &[0, 2, 1]),
    (4, &[0, 1, 2]),
    (5, &[0, 3, 2, 4]),
    (6, &[0, 2, 1, 3]),
    (7, &[0, 6, 2, 1, 3]),
    (8, &[0, 1, 4, 7]),
    (9, &[0, 3, 5, 7, 8]),
    (10, &[0, 7, 6, 8, 9]),
    (11, &[0, 8, 10, 4, 1]),
    (12, &[0, 9, 10, 5, 11]),
    (13, &[0, 10, 11, 12, 7]),
];

// ---- Date conversion matching Python datetime.date(1900, 1, 1).toordinal() = 693596 ----

fn is_leap(y: i32) -> bool {
    (y % 4 == 0 && y % 100 != 0) || (y % 400 == 0)
}

fn days_in_month(y: i32, m: u8) -> u8 {
    match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => if is_leap(y) { 29 } else { 28 },
        _ => 30,
    }
}

/// Convert u16 days-since-1900-01-01 (+1) to (year, month, day) matching Python `date.fromordinal(693596 + v - 1)`.
#[inline]
pub fn u16_to_ymd(v: u16) -> (i32, u8, u8) {
    if v == 0 {
        return (0, 0, 0);
    }
    // Howard Hinnant civil_from_days: 1900-01-01 is day -25567 relative to 1970-01-01
    let z = (v as i32 - 1) - 25567 + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = (z - era * 146097) as u32; // [0, 146096]
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365; // [0, 399]
    let y = (yoe as i32) + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y_out = if m <= 2 { y + 1 } else { y };
    let _ = days_in_month;
    (y_out, m as u8, d as u8)
}

#[inline]
pub fn age_from_bdate_u16(b_u16: u16, ry: i32, rm: u8, rd: u8) -> u8 {
    if b_u16 == 0 {
        return 0xFF;
    }
    let (by, bm, bd) = u16_to_ymd(b_u16);
    let mut age = ry - by;
    if (rm, rd) < (bm, bd) {
        age -= 1;
    }
    age.clamp(0, 127) as u8
}

// ---- Low-level binary packing helpers ----

pub fn pack_varint_signed(vals: &[i64]) -> Vec<u8> {
    let mut out = Vec::with_capacity(vals.len() * 2);
    for &d in vals {
        let mut z: u64 = ((d << 1) ^ (d >> 63)) as u64;
        while z >= 0x80 {
            out.push(((z & 0x7F) as u8) | 0x80);
            z >>= 7;
        }
        out.push(z as u8);
    }
    out
}

pub fn unpack_varint_signed(buf: &[u8], n: usize) -> Vec<i64> {
    let mut out = Vec::with_capacity(n.min(1 << 20));
    let mut pos = 0usize;
    for _ in 0..n {
        if pos >= buf.len() {
            out.push(0);
            continue;
        }
        let mut b = buf[pos];
        pos += 1;
        let z: u64 = if b < 0x80 {
            b as u64
        } else {
            let mut acc = (b & 0x7F) as u64;
            let mut shift = 7u32;
            loop {
                if pos >= buf.len() {
                    break;
                }
                b = buf[pos];
                pos += 1;
                if shift < 64 {
                    acc |= ((b & 0x7F) as u64) << shift;
                }
                if b < 0x80 {
                    break;
                }
                shift = shift.saturating_add(7);
            }
            acc
        };
        let v = ((z >> 1) as i64) ^ -((z & 1) as i64);
        out.push(v);
    }
    out
}

pub fn pack_delta_varint(vals: &[i64]) -> Vec<u8> {
    let mut out = Vec::with_capacity(vals.len() * 2);
    let mut prev: i64 = 0;
    for &v in vals {
        let d = v.wrapping_sub(prev);
        prev = v;
        let mut z: u64 = ((d << 1) ^ (d >> 63)) as u64;
        while z >= 0x80 {
            out.push(((z & 0x7F) as u8) | 0x80);
            z >>= 7;
        }
        out.push(z as u8);
    }
    out
}

pub fn unpack_delta_varint(buf: &[u8], n: usize) -> Vec<i64> {
    let mut out = Vec::with_capacity(n.min(1 << 20));
    let mut pos = 0usize;
    let mut acc: i64 = 0;
    for _ in 0..n {
        if pos >= buf.len() {
            out.push(acc);
            continue;
        }
        let mut b = buf[pos];
        pos += 1;
        let z: u64 = if b < 0x80 {
            b as u64
        } else {
            let mut v = (b & 0x7F) as u64;
            let mut shift = 7u32;
            loop {
                if pos >= buf.len() {
                    break;
                }
                b = buf[pos];
                pos += 1;
                if shift < 64 {
                    v |= ((b & 0x7F) as u64) << shift;
                }
                if b < 0x80 {
                    break;
                }
                shift = shift.saturating_add(7);
            }
            v
        };
        acc = acc.wrapping_add(((z >> 1) as i64) ^ -((z & 1) as i64));
        out.push(acc);
    }
    out
}

pub fn pack_u16_transposed(vals: &[u16]) -> Vec<u8> {
    let n = vals.len();
    let mut out = vec![0u8; n * 2];
    for (i, &v) in vals.iter().enumerate() {
        out[i] = (v & 0xFF) as u8;
        out[n + i] = (v >> 8) as u8;
    }
    out
}

pub fn unpack_u16_transposed(buf: &[u8], n: usize) -> Vec<u16> {
    if n == 0 {
        return Vec::new();
    }
    if buf.len() < n.saturating_mul(2) {
        return vec![0u16; n];
    }
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        out.push((buf[i] as u16) | ((buf[n + i] as u16) << 8));
    }
    out
}

pub fn pack_i16_transposed(vals: &[i16]) -> Vec<u8> {
    let n = vals.len();
    let mut out = vec![0u8; n * 2];
    for (i, &v) in vals.iter().enumerate() {
        let u = v as u16;
        out[i] = (u & 0xFF) as u8;
        out[n + i] = (u >> 8) as u8;
    }
    out
}

pub fn unpack_i16_transposed(buf: &[u8], n: usize) -> Vec<i16> {
    if n == 0 {
        return Vec::new();
    }
    if buf.len() < n.saturating_mul(2) {
        return vec![0i16; n];
    }
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        out.push(((buf[i] as u16) | ((buf[n + i] as u16) << 8)) as i16);
    }
    out
}

pub fn pack_i32_transposed(vals: &[i32]) -> Vec<u8> {
    let n = vals.len();
    let mut out = vec![0u8; n * 4];
    for (i, &v) in vals.iter().enumerate() {
        let b = v.to_le_bytes();
        out[i] = b[0];
        out[n + i] = b[1];
        out[2 * n + i] = b[2];
        out[3 * n + i] = b[3];
    }
    out
}

pub fn unpack_i32_transposed(buf: &[u8], n: usize) -> Vec<i32> {
    if n == 0 {
        return Vec::new();
    }
    if buf.len() < n.saturating_mul(4) {
        return vec![0i32; n];
    }
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        out.push(i32::from_le_bytes([buf[i], buf[n + i], buf[2 * n + i], buf[3 * n + i]]));
    }
    out
}

pub fn pack_i64_transposed(vals: &[i64]) -> Vec<u8> {
    let n = vals.len();
    let mut out = vec![0u8; n * 8];
    for (i, &v) in vals.iter().enumerate() {
        let b = v.to_le_bytes();
        for p in 0..8 {
            out[p * n + i] = b[p];
        }
    }
    out
}

pub fn unpack_i64_transposed(buf: &[u8], n: usize) -> Vec<i64> {
    if n == 0 {
        return Vec::new();
    }
    if buf.len() < n.saturating_mul(8) {
        return vec![0i64; n];
    }
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let mut b = [0u8; 8];
        for p in 0..8 {
            b[p] = buf[p * n + i];
        }
        out.push(i64::from_le_bytes(b));
    }
    out
}

pub fn pack_idx_arr(vals: &[u32], dict_len: usize) -> Vec<u8> {
    if vals.is_empty() {
        return Vec::new();
    }
    if dict_len <= 256 {
        let mut out = Vec::with_capacity(1 + vals.len());
        out.push(1);
        for &v in vals {
            out.push(v as u8);
        }
        out
    } else if dict_len <= 65536 {
        let u16s: Vec<u16> = vals.iter().map(|&v| v as u16).collect();
        let tr = pack_u16_transposed(&u16s);
        let mut out = Vec::with_capacity(1 + tr.len());
        out.push(2);
        out.extend_from_slice(&tr);
        out
    } else {
        let i32s: Vec<i32> = vals.iter().map(|&v| v as i32).collect();
        let tr = pack_i32_transposed(&i32s);
        let mut out = Vec::with_capacity(1 + tr.len());
        out.push(4);
        out.extend_from_slice(&tr);
        out
    }
}

pub fn unpack_idx_arr(buf: &[u8], n: usize) -> Vec<u32> {
    if n == 0 {
        return Vec::new();
    }
    if buf.is_empty() {
        return vec![0u32; n];
    }
    match buf[0] {
        1 => {
            if buf.len() < 1usize.saturating_add(n) {
                return vec![0u32; n];
            }
            buf[1..1 + n].iter().map(|&b| b as u32).collect()
        }
        2 => unpack_u16_transposed(&buf[1..], n).into_iter().map(|v| v as u32).collect(),
        _ => unpack_i32_transposed(&buf[1..], n).into_iter().map(|v| v as u32).collect(),
    }
}

/// Optimal u16/u32 index array codec: splits u16 into hi (RANS1/RANS0) + lo conditioned on hi (up to 32 ctxs)!
/// Saves ~28 KB on club, hgc_ids, nat_exc and decodes in ~0.2ms!
pub fn pack_idx_opt(vals: &[u32], dict_len: usize) -> Vec<u8> {
    let n = vals.len();
    if n == 0 {
        return vec![0];
    }
    // Candidate 0: classic pack_idx_arr + compress_optimal
    let c0 = cm::compress_optimal(&pack_idx_arr(vals, dict_len));
    let mut best = Vec::with_capacity(1 + c0.len());
    best.push(0);
    best.extend_from_slice(&c0);

    if dict_len > 256 && dict_len <= 65536 && n >= 256 {
        let mut hi = Vec::with_capacity(n);
        let mut lo = Vec::with_capacity(n);
        let mut max_hi = 0u8;
        for &v in vals {
            let h = ((v >> 8) & 0xFF) as u8;
            if h > max_hi { max_hi = h; }
            hi.push(h);
            lo.push((v & 0xFF) as u8);
        }
        let n_hi = (max_hi as usize) + 1;
        let c_hi = cm::compress_optimal(&hi);
        // Mode 1: independent hi + lo streams
        let c_lo1 = cm::compress_optimal(&lo);
        let len1 = 1 + 4 + c_hi.len() + c_lo1.len();
        if len1 < best.len() {
            best.clear();
            best.reserve(len1);
            best.push(1);
            best.extend_from_slice(&(c_hi.len() as u32).to_le_bytes());
            best.extend_from_slice(&c_hi);
            best.extend_from_slice(&c_lo1);
        }
        // Mode 2: hi + lo conditioned on hi (clamped to <= 32 contexts via multi-ctx rANS!)
        if n_hi >= 2 && n_hi <= 64 {
            let n_ctx = n_hi.min(32);
            let ctxs: Vec<u16> = hi.iter().map(|&h| (h as usize).min(n_ctx - 1) as u16).collect();
            let c_lo2 = rans::pack_rans_blob(&lo, &ctxs, 256, n_ctx);
            let len2 = 2 + 4 + c_hi.len() + c_lo2.len();
            if len2 < best.len() {
                best.clear();
                best.reserve(len2);
                best.push(2);
                best.push(n_ctx as u8);
                best.extend_from_slice(&(c_hi.len() as u32).to_le_bytes());
                best.extend_from_slice(&c_hi);
                best.extend_from_slice(&c_lo2);
            }
        }
    }
    best
}

pub fn unpack_idx_opt(blob: &[u8], n: usize) -> Vec<u32> {
    if n == 0 {
        return Vec::new();
    }
    if blob.is_empty() {
        return vec![0u32; n];
    }
    match blob[0] {
        0 => unpack_idx_arr(&cm::decompress_optimal(&blob[1..]), n),
        1 => {
            if blob.len() < 5 {
                return vec![0u32; n];
            }
            let lhi = u32::from_le_bytes(blob[1..5].try_into().unwrap()) as usize;
            if 5usize.saturating_add(lhi) > blob.len() {
                return vec![0u32; n];
            }
            let hi = cm::decompress_optimal(&blob[5..5 + lhi]);
            let lo = cm::decompress_optimal(&blob[5 + lhi..]);
            (0..n)
                .map(|i| {
                    let l = lo.get(i).copied().unwrap_or(0) as u32;
                    let h = hi.get(i).copied().unwrap_or(0) as u32;
                    l | (h << 8)
                })
                .collect()
        }
        2 => {
            if blob.len() < 6 {
                return vec![0u32; n];
            }
            let n_ctx = (blob[1] as usize).max(1);
            let lhi = u32::from_le_bytes(blob[2..6].try_into().unwrap()) as usize;
            if 6usize.saturating_add(lhi) > blob.len() {
                return vec![0u32; n];
            }
            let mut hi = cm::decompress_optimal(&blob[6..6 + lhi]);
            hi.resize(n, 0);
            let ctxs: Vec<u16> = hi.iter().map(|&h| (h as usize).min(n_ctx - 1) as u16).collect();
            let lo = rans::unpack_rans_blob(&blob[6 + lhi..], &ctxs);
            (0..n)
                .map(|i| {
                    let l = lo.get(i).copied().unwrap_or(0) as u32;
                    let h = hi[i] as u32;
                    l | (h << 8)
                })
                .collect()
        }
        _ => vec![0u32; n],
    }
}

pub fn pack_sparse_exc(excs: &[(u32, i32)]) -> Vec<u8> {
    if excs.is_empty() {
        return Vec::new();
    }
    let idxs: Vec<i64> = excs.iter().map(|e| e.0 as i64).collect();
    let vals: Vec<i64> = excs.iter().map(|e| e.1 as i64).collect();
    let bi = pack_delta_varint(&idxs);
    let bv = pack_varint_signed(&vals);
    let mut raw = Vec::with_capacity(8 + bi.len() + bv.len());
    raw.extend_from_slice(&(excs.len() as u32).to_le_bytes());
    raw.extend_from_slice(&(bi.len() as u32).to_le_bytes());
    raw.extend_from_slice(&bi);
    raw.extend_from_slice(&bv);
    cm::compress_fast(&raw)
}

pub fn unpack_sparse_exc(blob: &[u8]) -> Vec<(u32, i32)> {
    if blob.is_empty() {
        return Vec::new();
    }
    let raw = cm::decompress_optimal(blob);
    if raw.len() < 8 {
        return Vec::new();
    }
    let cnt = u32::from_le_bytes([raw[0], raw[1], raw[2], raw[3]]) as usize;
    let li = u32::from_le_bytes([raw[4], raw[5], raw[6], raw[7]]) as usize;
    if 8usize.saturating_add(li) > raw.len() {
        return Vec::new();
    }
    let max_cnt = li.min(raw.len() - 8 - li);
    let safe_cnt = cnt.min(max_cnt);
    if safe_cnt == 0 {
        return Vec::new();
    }
    let idxs = unpack_delta_varint(&raw[8..8 + li], safe_cnt);
    let vals = unpack_varint_signed(&raw[8 + li..], safe_cnt);
    idxs.into_iter().zip(vals.into_iter()).map(|(i, v)| (i as u32, v as i32)).collect()
}

pub fn pack_int_adaptive(vals: &[i64]) -> Vec<u8> {
    let n = vals.len();
    if n == 0 {
        return vec![0];
    }
    let mut vmin = i64::MAX;
    let mut vmax = i64::MIN;
    for &v in vals {
        if v < vmin { vmin = v; }
        if v > vmax { vmax = v; }
    }
    let fits_i32 = vmin >= i32::MIN as i64 && vmax <= i32::MAX as i64;
    let tc_b: u8 = if fits_i32 { 4 } else { 8 };

    let raw_bytes: Vec<u8> = if fits_i32 {
        let mut b = Vec::with_capacity(n * 4);
        for &v in vals { b.extend_from_slice(&(v as i32).to_le_bytes()); }
        b
    } else {
        let mut b = Vec::with_capacity(n * 8);
        for &v in vals { b.extend_from_slice(&v.to_le_bytes()); }
        b
    };
    let tr_bytes: Vec<u8> = if fits_i32 {
        let v32: Vec<i32> = vals.iter().map(|&v| v as i32).collect();
        pack_i32_transposed(&v32)
    } else {
        pack_i64_transposed(vals)
    };

    let c0 = cm::compress_optimal(&tr_bytes);
    let mut best = Vec::with_capacity(2 + c0.len());
    best.push(0);
    best.push(tc_b);
    best.extend_from_slice(&c0);

    let c1 = cm::compress_optimal(&raw_bytes);
    if 2 + c1.len() < best.len() {
        best.clear();
        best.push(1);
        best.push(tc_b);
        best.extend_from_slice(&c1);
    }

    if n >= 64 {
        let mut cnt: HashMap<i64, u32> = HashMap::new();
        for &v in vals {
            *cnt.entry(v).or_insert(0) += 1;
        }
        let n_uniq = cnt.len();
        let mut freq_v: Vec<(i64, u32)> = cnt.iter().map(|(&v, &c)| (v, c)).collect();
        freq_v.sort_unstable_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

        // Mode 2: top-255 1-byte dict + sparse inline
        let n_top = freq_v.len().min(255);
        let mut tmap: HashMap<i64, u8> = HashMap::with_capacity(n_top);
        let mut top_vals = Vec::with_capacity(n_top);
        for i in 0..n_top {
            tmap.insert(freq_v[i].0, i as u8);
            top_vals.push(freq_v[i].0);
        }
        let mut codes = Vec::with_capacity(n);
        let mut inl = Vec::new();
        for &v in vals {
            if let Some(&c) = tmap.get(&v) {
                codes.push(c);
            } else {
                codes.push(255);
                inl.push(v);
            }
        }
        let c_codes = cm::compress_optimal(&codes);
        let d_raw: Vec<u8> = if fits_i32 {
            let mut b = Vec::with_capacity(n_top * 4);
            for &v in &top_vals { b.extend_from_slice(&(v as i32).to_le_bytes()); }
            b
        } else {
            let mut b = Vec::with_capacity(n_top * 8);
            for &v in &top_vals { b.extend_from_slice(&v.to_le_bytes()); }
            b
        };
        let c_dict = cm::compress_optimal(&d_raw);
        let (inl_mode, c_inl) = if inl.is_empty() {
            (0u8, Vec::new())
        } else {
            let ir: Vec<u8> = if fits_i32 {
                let mut b = Vec::with_capacity(inl.len() * 4);
                for &v in &inl { b.extend_from_slice(&(v as i32).to_le_bytes()); }
                b
            } else {
                let mut b = Vec::with_capacity(inl.len() * 8);
                for &v in &inl { b.extend_from_slice(&v.to_le_bytes()); }
                b
            };
            let it: Vec<u8> = if fits_i32 {
                let v32: Vec<i32> = inl.iter().map(|&v| v as i32).collect();
                pack_i32_transposed(&v32)
            } else {
                pack_i64_transposed(&inl)
            };
            let cr = cm::compress_optimal(&ir);
            let ct = cm::compress_optimal(&it);
            if cr.len() <= ct.len() { (0u8, cr) } else { (1u8, ct) }
        };
        let cand2_len = 16 + c_codes.len() + c_dict.len() + c_inl.len();
        if cand2_len < best.len() {
            best.clear();
            best.reserve(cand2_len);
            best.push(2);
            best.push(tc_b);
            best.push(n_top as u8);
            best.push(inl_mode);
            best.extend_from_slice(&(c_codes.len() as u32).to_le_bytes());
            best.extend_from_slice(&(c_dict.len() as u32).to_le_bytes());
            best.extend_from_slice(&(inl.len() as u32).to_le_bytes());
            best.extend_from_slice(&c_codes);
            best.extend_from_slice(&c_dict);
            best.extend_from_slice(&c_inl);
        }

        // Mode 3: sorted delta-varint dict + transposed u16 index
        if n_uniq <= 65535 {
            let mut u_sorted: Vec<i64> = cnt.keys().copied().collect();
            u_sorted.sort_unstable();
            let mut u2i: HashMap<i64, u16> = HashMap::with_capacity(n_uniq);
            for (idx, &v) in u_sorted.iter().enumerate() {
                u2i.insert(v, idx as u16);
            }
            let s_idx: Vec<u16> = vals.iter().map(|v| u2i[v]).collect();
            let c_ud = cm::compress_optimal(&pack_delta_varint(&u_sorted));
            let c_si = cm::compress_optimal(&pack_u16_transposed(&s_idx));
            let cand3_len = 9 + c_ud.len() + c_si.len();
            if cand3_len < best.len() {
                best.clear();
                best.reserve(cand3_len);
                best.push(3);
                best.extend_from_slice(&(n_uniq as u32).to_le_bytes());
                best.extend_from_slice(&(c_ud.len() as u32).to_le_bytes());
                best.extend_from_slice(&c_ud);
                best.extend_from_slice(&c_si);
            }
        }
    }
    best
}

pub fn unpack_int_adaptive(blob: &[u8], n: usize) -> Vec<i64> {
    if n == 0 {
        return Vec::new();
    }
    if blob.len() < 2 {
        return vec![0i64; n];
    }
    match blob[0] {
        0 => {
            let raw = cm::decompress_optimal(&blob[2..]);
            if blob[1] == 4 {
                unpack_i32_transposed(&raw, n).into_iter().map(|v| v as i64).collect()
            } else {
                unpack_i64_transposed(&raw, n)
            }
        }
        1 => {
            let raw = cm::decompress_optimal(&blob[2..]);
            if blob[1] == 4 {
                if raw.len() < n.saturating_mul(4) {
                    return vec![0i64; n];
                }
                (0..n).map(|i| i32::from_le_bytes([raw[i * 4], raw[i * 4 + 1], raw[i * 4 + 2], raw[i * 4 + 3]]) as i64).collect()
            } else {
                if raw.len() < n.saturating_mul(8) {
                    return vec![0i64; n];
                }
                (0..n).map(|i| i64::from_le_bytes(raw[i * 8..i * 8 + 8].try_into().unwrap())).collect()
            }
        }
        2 => {
            if blob.len() < 16 {
                return vec![0i64; n];
            }
            let is_i32 = blob[1] == 4;
            let n_top = blob[2] as usize;
            let inl_mode = blob[3];
            let lc = u32::from_le_bytes(blob[4..8].try_into().unwrap()) as usize;
            let ld = u32::from_le_bytes(blob[8..12].try_into().unwrap()) as usize;
            let n_inl = u32::from_le_bytes(blob[12..16].try_into().unwrap()) as usize;
            let off_d = 16usize.saturating_add(lc);
            let off_i = off_d.saturating_add(ld);
            if off_i > blob.len() || n_inl > n {
                return vec![0i64; n];
            }
            let codes = cm::decompress_optimal(&blob[16..off_d]);
            let d_raw = cm::decompress_optimal(&blob[off_d..off_i]);
            let elem_w = if is_i32 { 4usize } else { 8usize };
            if d_raw.len() < n_top.saturating_mul(elem_w) {
                return vec![0i64; n];
            }
            let d_vals: Vec<i64> = if is_i32 {
                (0..n_top).map(|i| i32::from_le_bytes(d_raw[i * 4..i * 4 + 4].try_into().unwrap()) as i64).collect()
            } else {
                (0..n_top).map(|i| i64::from_le_bytes(d_raw[i * 8..i * 8 + 8].try_into().unwrap())).collect()
            };
            let inl_vals: Vec<i64> = if n_inl == 0 {
                Vec::new()
            } else {
                let raw = cm::decompress_optimal(&blob[off_i..]);
                if inl_mode == 0 {
                    if raw.len() < n_inl.saturating_mul(elem_w) {
                        vec![0i64; n_inl]
                    } else if is_i32 {
                        (0..n_inl).map(|i| i32::from_le_bytes(raw[i * 4..i * 4 + 4].try_into().unwrap()) as i64).collect()
                    } else {
                        (0..n_inl).map(|i| i64::from_le_bytes(raw[i * 8..i * 8 + 8].try_into().unwrap())).collect()
                    }
                } else if is_i32 {
                    unpack_i32_transposed(&raw, n_inl).into_iter().map(|v| v as i64).collect()
                } else {
                    unpack_i64_transposed(&raw, n_inl)
                }
            };
            let mut out = Vec::with_capacity(n);
            let mut ip = 0usize;
            for i in 0..n {
                let c = codes.get(i).copied().unwrap_or(0);
                if c == 255 {
                    out.push(inl_vals.get(ip).copied().unwrap_or(0));
                    ip += 1;
                } else {
                    out.push(d_vals.get(c as usize).copied().unwrap_or(0));
                }
            }
            out
        }
        3 => {
            if blob.len() < 9 {
                return vec![0i64; n];
            }
            let n_uniq = u32::from_le_bytes(blob[1..5].try_into().unwrap()) as usize;
            let lud = u32::from_le_bytes(blob[5..9].try_into().unwrap()) as usize;
            if 9usize.saturating_add(lud) > blob.len() || n_uniq > 65536 {
                return vec![0i64; n];
            }
            let u_vals = unpack_delta_varint(&cm::decompress_optimal(&blob[9..9 + lud]), n_uniq);
            let s_idx = unpack_u16_transposed(&cm::decompress_optimal(&blob[9 + lud..]), n);
            s_idx.into_iter().map(|idx| u_vals.get(idx as usize).copied().unwrap_or(0)).collect()
        }
        _ => vec![0i64; n],
    }
}

pub fn pack_u16_dict(vals: &[u16]) -> Vec<u8> {
    let n = vals.len();
    if n == 0 {
        return vec![0];
    }
    let c0 = cm::compress_optimal(&pack_u16_transposed(vals));
    let mut best = Vec::with_capacity(1 + c0.len());
    best.push(0);
    best.extend_from_slice(&c0);

    if n >= 64 {
        let mut cnt: HashMap<u16, u32> = HashMap::new();
        for &v in vals {
            *cnt.entry(v).or_insert(0) += 1;
        }
        let mut fv: Vec<(u16, u32)> = cnt.into_iter().collect();
        fv.sort_unstable_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
        let n_top = fv.len().min(255);
        let mut tmap: HashMap<u16, u8> = HashMap::with_capacity(n_top);
        let mut top_v = Vec::with_capacity(n_top);
        for i in 0..n_top {
            tmap.insert(fv[i].0, i as u8);
            top_v.push(fv[i].0);
        }
        let mut codes = Vec::with_capacity(n);
        let mut escs = Vec::new();
        for &v in vals {
            if let Some(&c) = tmap.get(&v) {
                codes.push(c);
            } else {
                codes.push(255);
                escs.push(v);
            }
        }
        let c_codes = cm::compress_optimal(&codes);
        let c_dict = cm::compress_optimal(&pack_u16_transposed(&top_v));
        let c_escs = if escs.is_empty() { Vec::new() } else { cm::compress_optimal(&pack_u16_transposed(&escs)) };
        let clen = 14 + c_codes.len() + c_dict.len() + c_escs.len();
        if clen < best.len() {
            best.clear();
            best.reserve(clen);
            best.push(1);
            best.push(n_top as u8);
            best.extend_from_slice(&(escs.len() as u32).to_le_bytes());
            best.extend_from_slice(&(c_codes.len() as u32).to_le_bytes());
            best.extend_from_slice(&(c_dict.len() as u32).to_le_bytes());
            best.extend_from_slice(&c_codes);
            best.extend_from_slice(&c_dict);
            best.extend_from_slice(&c_escs);
        }
    }
    best
}

pub fn unpack_u16_dict(blob: &[u8], n: usize) -> Vec<u16> {
    if n == 0 {
        return Vec::new();
    }
    if blob.is_empty() {
        return vec![0u16; n];
    }
    if blob[0] == 0 {
        return unpack_u16_transposed(&cm::decompress_optimal(&blob[1..]), n);
    }
    if blob.len() < 14 {
        return vec![0u16; n];
    }
    let n_top = blob[1] as usize;
    let n_esc = u32::from_le_bytes(blob[2..6].try_into().unwrap()) as usize;
    let lc = u32::from_le_bytes(blob[6..10].try_into().unwrap()) as usize;
    let ld = u32::from_le_bytes(blob[10..14].try_into().unwrap()) as usize;
    let off_d = 14usize.saturating_add(lc);
    let off_e = off_d.saturating_add(ld);
    if off_e > blob.len() || n_esc > n {
        return vec![0u16; n];
    }
    let codes = cm::decompress_optimal(&blob[14..off_d]);
    let d_arr = unpack_u16_transposed(&cm::decompress_optimal(&blob[off_d..off_e]), n_top);
    let escs = if n_esc > 0 {
        unpack_u16_transposed(&cm::decompress_optimal(&blob[off_e..]), n_esc)
    } else {
        Vec::new()
    };
    let mut out = Vec::with_capacity(n);
    let mut ep = 0usize;
    for i in 0..n {
        let c = codes.get(i).copied().unwrap_or(0);
        if c == 255 {
            out.push(escs.get(ep).copied().unwrap_or(0));
            ep += 1;
        } else {
            out.push(d_arr.get(c as usize).copied().unwrap_or(0));
        }
    }
    out
}

fn intern_bytes<'a>(vals: &[&'a [u8]]) -> (Vec<u8>, Vec<u8>) {
    let mut map: HashMap<&'a [u8], u32> = HashMap::new();
    let mut keys: Vec<&'a [u8]> = Vec::new();
    let mut ids = Vec::with_capacity(vals.len());
    for &s in vals {
        let id = match map.get(s) {
            Some(&id) => id,
            None => {
                let id = keys.len() as u32;
                map.insert(s, id);
                keys.push(s);
                id
            }
        };
        ids.push(id);
    }
    let mut nul = Vec::new();
    for (i, k) in keys.iter().enumerate() {
        if i > 0 {
            nul.push(0);
        }
        nul.extend_from_slice(k);
    }
    (pack_idx_arr(&ids, keys.len().max(1)), nul)
}

pub fn split_nul(raw: &[u8]) -> Vec<&[u8]> {
    if raw.is_empty() {
        return vec![b""];
    }
    raw.split(|&b| b == 0).collect()
}

/// Split-lane varint for signed/delta i64 arrays (~0.2ms decode, beats CM on uid & save_uid_diff!).
/// Mode 0: classic varint + compress_optimal; Mode 1: inline 0..251 + split u8/u16/u32/u64 byte lanes!
pub fn pack_i64_lanes(vals: &[i64], is_delta: bool) -> Vec<u8> {
    let n = vals.len();
    if n == 0 {
        return vec![0];
    }
    // Candidate 0: classic varint + compress_optimal
    let raw_v = if is_delta { pack_delta_varint(vals) } else { pack_varint_signed(vals) };
    let c0 = cm::compress_optimal(&raw_v);
    let mut best = Vec::with_capacity(1 + c0.len());
    best.push(0);
    best.extend_from_slice(&c0);

    // Candidate 1: inline 0..=251 in cls, 252=u8(v-252), 253=u16, 254=u32, 255=u64
    let mut cls = Vec::with_capacity(n);
    let mut b_u8 = Vec::new();
    let mut u16_0 = Vec::new();
    let mut u16_1 = Vec::new();
    let mut u32_l: [Vec<u8>; 4] = Default::default();
    let mut u64_l: [Vec<u8>; 8] = Default::default();

    let mut prev: i64 = 0;
    for &v in vals {
        let d = if is_delta {
            let dd = v.wrapping_sub(prev);
            prev = v;
            dd
        } else {
            v
        };
        let z: u64 = ((d << 1) ^ (d >> 63)) as u64;
        if z <= 251 {
            cls.push(z as u8);
        } else if z <= 507 {
            cls.push(252);
            b_u8.push((z - 252) as u8);
        } else if z <= 0xFFFF {
            cls.push(253);
            u16_0.push((z & 0xFF) as u8);
            u16_1.push(((z >> 8) & 0xFF) as u8);
        } else if z <= 0xFFFF_FFFF {
            cls.push(254);
            let b = (z as u32).to_le_bytes();
            for k in 0..4 { u32_l[k].push(b[k]); }
        } else {
            cls.push(255);
            let b = z.to_le_bytes();
            for k in 0..8 { u64_l[k].push(b[k]); }
        }
    }

    let mut streams: Vec<Vec<u8>> = Vec::with_capacity(16);
    streams.push(cm::compress_optimal(&cls));
    streams.push(cm::compress_fast(&b_u8));
    streams.push(cm::compress_fast(&u16_0));
    streams.push(cm::compress_fast(&u16_1));
    for k in 0..4 { streams.push(cm::compress_fast(&u32_l[k])); }
    for k in 0..8 { streams.push(cm::compress_fast(&u64_l[k])); }

    let total_len: usize = 1 + 16 * 4 + streams.iter().map(|s| s.len()).sum::<usize>();
    if total_len < best.len() {
        best.clear();
        best.reserve(total_len);
        best.push(1);
        for s in &streams {
            best.extend_from_slice(&(s.len() as u32).to_le_bytes());
        }
        for s in &streams {
            best.extend_from_slice(s);
        }
    }
    best
}

pub fn unpack_i64_lanes(blob: &[u8], n: usize, is_delta: bool) -> Vec<i64> {
    if n == 0 {
        return Vec::new();
    }
    if blob.is_empty() {
        return vec![0i64; n];
    }
    if blob[0] == 0 {
        let raw = cm::decompress_optimal(&blob[1..]);
        return if is_delta { unpack_delta_varint(&raw, n) } else { unpack_varint_signed(&raw, n) };
    }
    if blob.len() < 1 + 16 * 4 {
        return vec![0i64; n];
    }
    let mut lens = [0usize; 16];
    let mut off = 1usize;
    let mut total_l: usize = 1 + 16 * 4;
    for k in 0..16 {
        lens[k] = u32::from_le_bytes(blob[off..off + 4].try_into().unwrap()) as usize;
        off += 4;
        total_l = total_l.saturating_add(lens[k]);
    }
    if total_l > blob.len() {
        return vec![0i64; n];
    }
    let mut parts: Vec<Vec<u8>> = Vec::with_capacity(16);
    for k in 0..16 {
        parts.push(cm::decompress_optimal(&blob[off..off + lens[k]]));
        off += lens[k];
    }
    let cls = &parts[0];
    let mut i8 = 0usize;
    let mut i16p = 0usize;
    let mut i32p = 0usize;
    let mut i64p = 0usize;
    let mut out = Vec::with_capacity(n);
    let mut acc: i64 = 0;
    for i in 0..n {
        let c = cls.get(i).copied().unwrap_or(0);
        let z: u64 = if c <= 251 {
            c as u64
        } else if c == 252 {
            let v = 252 + (parts[1].get(i8).copied().unwrap_or(0) as u64);
            i8 += 1;
            v
        } else if c == 253 {
            let v = (parts[2].get(i16p).copied().unwrap_or(0) as u64)
                | ((parts[3].get(i16p).copied().unwrap_or(0) as u64) << 8);
            i16p += 1;
            v
        } else if c == 254 {
            let v = u32::from_le_bytes([
                parts[4].get(i32p).copied().unwrap_or(0),
                parts[5].get(i32p).copied().unwrap_or(0),
                parts[6].get(i32p).copied().unwrap_or(0),
                parts[7].get(i32p).copied().unwrap_or(0),
            ]) as u64;
            i32p += 1;
            v
        } else {
            let v = u64::from_le_bytes([
                parts[8].get(i64p).copied().unwrap_or(0),
                parts[9].get(i64p).copied().unwrap_or(0),
                parts[10].get(i64p).copied().unwrap_or(0),
                parts[11].get(i64p).copied().unwrap_or(0),
                parts[12].get(i64p).copied().unwrap_or(0),
                parts[13].get(i64p).copied().unwrap_or(0),
                parts[14].get(i64p).copied().unwrap_or(0),
                parts[15].get(i64p).copied().unwrap_or(0),
            ]);
            i64p += 1;
            v
        };
        let d = ((z >> 1) as i64) ^ -((z & 1) as i64);
        if is_delta {
            acc = acc.wrapping_add(d);
            out.push(acc);
        } else {
            out.push(d);
        }
    }
    out
}

/// Frequent-Dict (top-254 inline + lex front-coded mid-freq) + Inline Singletons for player names.
/// Competes automatically against plain LZ+RANS1; decodes 44k names in ~1-2ms with <256 KB scratch!
pub fn pack_names_col(items: &[&[u8]]) -> Vec<u8> {
    let n = items.len();
    let mut flat = Vec::with_capacity(n * 8);
    for (i, s) in items.iter().enumerate() {
        if i > 0 { flat.push(0); }
        flat.extend_from_slice(s);
    }
    let c0 = cm::compress_optimal(&flat);
    let mut best = Vec::with_capacity(1 + c0.len());
    best.push(0);
    best.extend_from_slice(&c0);

    if n < 256 {
        return best;
    }

    let mut counts: HashMap<&[u8], u32> = HashMap::with_capacity(n / 2);
    for &s in items {
        *counts.entry(s).or_insert(0) += 1;
    }

    let mut freq_items: Vec<(&[u8], u32)> = counts
        .into_iter()
        .filter(|&(_, c)| c >= 2)
        .collect();
    if freq_items.len() < 16 {
        return best;
    }
    freq_items.sort_unstable_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(b.0)));

    let n_top = freq_items.len().min(254);
    let mut top_map: HashMap<&[u8], u8> = HashMap::with_capacity(n_top);
    let mut top_raw = Vec::with_capacity(n_top * 8);
    for i in 0..n_top {
        let s = freq_items[i].0;
        top_map.insert(s, i as u8);
        if i > 0 { top_raw.push(0); }
        top_raw.extend_from_slice(s);
    }

    // Mid-frequency strings (count >= 2 beyond top 254): sort lexicographically & front-code!
    let mut mid_strs: Vec<&[u8]> = freq_items[n_top..].iter().map(|&(s, _)| s).collect();
    if mid_strs.len() > 65535 {
        mid_strs.truncate(65535);
    }
    mid_strs.sort_unstable();
    let n_mid = mid_strs.len();
    let mut mid_map: HashMap<&[u8], u16> = HashMap::with_capacity(n_mid);
    let mut mid_lcp = Vec::with_capacity(n_mid);
    let mut mid_slen = Vec::with_capacity(n_mid);
    let mut mid_sufs = Vec::with_capacity(n_mid * 5);
    let mut prev_s: &[u8] = b"";
    for (idx, &s) in mid_strs.iter().enumerate() {
        mid_map.insert(s, idx as u16);
        let mut lcp = 0usize;
        let max_lcp = prev_s.len().min(s.len()).min(255);
        while lcp < max_lcp && prev_s[lcp] == s[lcp] {
            lcp += 1;
        }
        let suf = &s[lcp..];
        if suf.len() <= 255 {
            mid_lcp.push(lcp as u8);
            mid_slen.push(suf.len() as u8);
            mid_sufs.extend_from_slice(suf);
            prev_s = s;
        } else {
            // Very rare >255-byte name: treat as singleton instead of front-coded
            mid_map.remove(s);
            mid_lcp.push(0);
            mid_slen.push(0);
            prev_s = b"";
        }
    }

    let mut tags = Vec::with_capacity(n);
    let mut mid_lo = Vec::new();
    let mut mid_hi = Vec::new();
    let mut singletons = Vec::new();
    let mut first_s = true;
    for &s in items {
        if let Some(&t) = top_map.get(s) {
            tags.push(t);
        } else if let Some(&mi) = mid_map.get(s) {
            tags.push(254);
            mid_lo.push((mi & 0xFF) as u8);
            if n_mid > 256 {
                mid_hi.push((mi >> 8) as u8);
            }
        } else {
            tags.push(255);
            if !first_s {
                singletons.push(0);
            }
            first_s = false;
            singletons.extend_from_slice(s);
        }
    }

    let c_tags = cm::compress_fast(&tags);
    let c_top = cm::compress_optimal(&top_raw);
    let c_mlcp = cm::compress_fast(&mid_lcp);
    let c_mslen = cm::compress_fast(&mid_slen);
    let c_msufs = cm::compress_optimal(&mid_sufs);
    let c_mlo = cm::compress_fast(&mid_lo);
    let c_mhi = cm::compress_fast(&mid_hi);
    let c_sing = cm::compress_optimal(&singletons);

    let cand_len = 1 + 4 + 4 + 8 * 4
        + c_tags.len() + c_top.len() + c_mlcp.len() + c_mslen.len()
        + c_msufs.len() + c_mlo.len() + c_mhi.len() + c_sing.len();
    if cand_len < best.len() {
        best.clear();
        best.reserve(cand_len);
        best.push(1);
        best.extend_from_slice(&(n_top as u32).to_le_bytes());
        best.extend_from_slice(&(n_mid as u32).to_le_bytes());
        for s in [&c_tags, &c_top, &c_mlcp, &c_mslen, &c_msufs, &c_mlo, &c_mhi, &c_sing] {
            best.extend_from_slice(&(s.len() as u32).to_le_bytes());
        }
        for s in [&c_tags, &c_top, &c_mlcp, &c_mslen, &c_msufs, &c_mlo, &c_mhi, &c_sing] {
            best.extend_from_slice(s);
        }
    }
    best
}

pub fn unpack_names_col(blob: &[u8], n: usize) -> Vec<u8> {
    if n == 0 || blob.is_empty() {
        return Vec::new();
    }
    if blob[0] == 0 {
        return cm::decompress_optimal(&blob[1..]);
    }
    if blob.len() < 41 {
        return Vec::new();
    }
    let _n_top = u32::from_le_bytes(blob[1..5].try_into().unwrap()) as usize;
    let n_mid = u32::from_le_bytes(blob[5..9].try_into().unwrap()) as usize;
    let mut lens = [0usize; 8];
    let mut off = 9usize;
    let mut total_l = 41usize;
    for k in 0..8 {
        lens[k] = u32::from_le_bytes(blob[off..off + 4].try_into().unwrap()) as usize;
        off += 4;
        total_l = total_l.saturating_add(lens[k]);
    }
    if total_l > blob.len() {
        return Vec::new();
    }
    let tags = cm::decompress_optimal(&blob[off..off + lens[0]]); off += lens[0];
    let top_raw = cm::decompress_optimal(&blob[off..off + lens[1]]); off += lens[1];
    let mid_lcp = cm::decompress_optimal(&blob[off..off + lens[2]]); off += lens[2];
    let mid_slen = cm::decompress_optimal(&blob[off..off + lens[3]]); off += lens[3];
    let mid_sufs = cm::decompress_optimal(&blob[off..off + lens[4]]); off += lens[4];
    let mid_lo = cm::decompress_optimal(&blob[off..off + lens[5]]); off += lens[5];
    let mid_hi = cm::decompress_optimal(&blob[off..off + lens[6]]); off += lens[6];
    let sing_raw = cm::decompress_optimal(&blob[off..off + lens[7]]);

    let top_sp = split_nul(&top_raw);
    let sing_sp = split_nul(&sing_raw);

    // Reconstruct front-coded mid-dict into flat buffer + (start, end) offsets
    let eff_mid = n_mid.min(mid_lcp.len()).min(mid_slen.len());
    let mut mid_buf: Vec<u8> = Vec::with_capacity(eff_mid.saturating_mul(8).min(1 << 22));
    let mut mid_ranges: Vec<(usize, usize)> = Vec::with_capacity(eff_mid);
    let mut suf_pos = 0usize;
    let mut prev_start = 0usize;
    for i in 0..eff_mid {
        let lcp = mid_lcp[i] as usize;
        let slen = mid_slen[i] as usize;
        let cur_start = mid_buf.len();
        if lcp > 0 && prev_start.saturating_add(lcp) <= mid_buf.len() {
            mid_buf.extend_from_within(prev_start..prev_start + lcp);
        }
        if suf_pos.saturating_add(slen) <= mid_sufs.len() {
            mid_buf.extend_from_slice(&mid_sufs[suf_pos..suf_pos + slen]);
            suf_pos += slen;
        }
        mid_ranges.push((cur_start, mid_buf.len()));
        prev_start = cur_start;
    }

    let mut out = Vec::with_capacity(n.saturating_mul(9).min(1 << 24));
    let mut mp = 0usize;
    let mut sp = 0usize;
    let mid_wide = n_mid > 256;
    for i in 0..n {
        if i > 0 { out.push(0); }
        let t = tags.get(i).copied().unwrap_or(255);
        if t < 254 {
            out.extend_from_slice(top_sp.get(t as usize).copied().unwrap_or(b""));
        } else if t == 254 {
            let mi = if mid_wide {
                (mid_lo.get(mp).copied().unwrap_or(0) as usize) | ((mid_hi.get(mp).copied().unwrap_or(0) as usize) << 8)
            } else {
                mid_lo.get(mp).copied().unwrap_or(0) as usize
            };
            mp += 1;
            if let Some(&(s0, s1)) = mid_ranges.get(mi) {
                out.extend_from_slice(&mid_buf[s0..s1]);
            }
        } else {
            out.extend_from_slice(sing_sp.get(sp).copied().unwrap_or(b""));
            sp += 1;
        }
    }
    out
}

/// Context-conditioned adaptive integer packer (Mode 4: top-255 1-byte dict + multi-context rANS on codes!).
/// Falls back to pack_int_adaptive (modes 0..3) if smaller.
pub fn pack_int_adaptive_ctx(vals: &[i64], ctxs: &[u16], n_ctx: usize) -> Vec<u8> {
    let mut best = pack_int_adaptive(vals);
    let n = vals.len();
    if n < 256 || ctxs.len() != n || n_ctx <= 1 {
        return best;
    }
    let mut vmin = i64::MAX;
    let mut vmax = i64::MIN;
    let mut cnt: HashMap<i64, u32> = HashMap::new();
    for &v in vals {
        if v < vmin { vmin = v; }
        if v > vmax { vmax = v; }
        *cnt.entry(v).or_insert(0) += 1;
    }
    let fits_i32 = vmin >= i32::MIN as i64 && vmax <= i32::MAX as i64;
    let tc_b: u8 = if fits_i32 { 4 } else { 8 };
    let mut freq_v: Vec<(i64, u32)> = cnt.into_iter().collect();
    freq_v.sort_unstable_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

    let n_top = freq_v.len().min(255);
    let mut tmap: HashMap<i64, u8> = HashMap::with_capacity(n_top);
    let mut top_vals = Vec::with_capacity(n_top);
    for i in 0..n_top {
        tmap.insert(freq_v[i].0, i as u8);
        top_vals.push(freq_v[i].0);
    }
    let mut codes = Vec::with_capacity(n);
    let mut inl = Vec::new();
    for &v in vals {
        if let Some(&c) = tmap.get(&v) {
            codes.push(c);
        } else {
            codes.push(255);
            inl.push(v);
        }
    }
    let n_syms = if inl.is_empty() { n_top } else { 256 };
    let c_codes = rans::pack_rans_blob(&codes, ctxs, n_syms.max(1), n_ctx);
    let d_raw: Vec<u8> = if fits_i32 {
        let mut b = Vec::with_capacity(n_top * 4);
        for &v in &top_vals { b.extend_from_slice(&(v as i32).to_le_bytes()); }
        b
    } else {
        let mut b = Vec::with_capacity(n_top * 8);
        for &v in &top_vals { b.extend_from_slice(&v.to_le_bytes()); }
        b
    };
    let c_dict = cm::compress_optimal(&d_raw);
    let c_inl = if inl.is_empty() { Vec::new() } else { pack_i64_lanes(&inl, false) };

    let cand4_len = 16 + c_codes.len() + c_dict.len() + c_inl.len();
    if cand4_len < best.len() {
        best.clear();
        best.reserve(cand4_len);
        best.push(4);
        best.push(tc_b);
        best.push(n_top as u8);
        best.push(0);
        best.extend_from_slice(&(c_codes.len() as u32).to_le_bytes());
        best.extend_from_slice(&(c_dict.len() as u32).to_le_bytes());
        best.extend_from_slice(&(inl.len() as u32).to_le_bytes());
        best.extend_from_slice(&c_codes);
        best.extend_from_slice(&c_dict);
        best.extend_from_slice(&c_inl);
    }
    best
}

pub fn unpack_int_adaptive_ctx(blob: &[u8], n: usize, ctxs: &[u16]) -> Vec<i64> {
    if n == 0 {
        return Vec::new();
    }
    if blob.is_empty() {
        return vec![0i64; n];
    }
    if blob[0] != 4 {
        return unpack_int_adaptive(blob, n);
    }
    if blob.len() < 16 {
        return vec![0i64; n];
    }
    let is_i32 = blob[1] == 4;
    let n_top = blob[2] as usize;
    let lc = u32::from_le_bytes(blob[4..8].try_into().unwrap()) as usize;
    let ld = u32::from_le_bytes(blob[8..12].try_into().unwrap()) as usize;
    let n_inl = u32::from_le_bytes(blob[12..16].try_into().unwrap()) as usize;
    let off_d = 16usize.saturating_add(lc);
    let off_i = off_d.saturating_add(ld);
    if off_i > blob.len() || n_inl > n {
        return vec![0i64; n];
    }
    let codes = rans::unpack_rans_blob(&blob[16..off_d], ctxs);
    let d_raw = cm::decompress_optimal(&blob[off_d..off_i]);
    let elem_w = if is_i32 { 4usize } else { 8usize };
    if d_raw.len() < n_top.saturating_mul(elem_w) {
        return vec![0i64; n];
    }
    let d_vals: Vec<i64> = if is_i32 {
        (0..n_top).map(|i| i32::from_le_bytes(d_raw[i * 4..i * 4 + 4].try_into().unwrap()) as i64).collect()
    } else {
        (0..n_top).map(|i| i64::from_le_bytes(d_raw[i * 8..i * 8 + 8].try_into().unwrap())).collect()
    };
    let inl_vals: Vec<i64> = if n_inl == 0 {
        Vec::new()
    } else {
        unpack_i64_lanes(&blob[off_i..], n_inl, false)
    };
    let mut out = Vec::with_capacity(n);
    let mut ip = 0usize;
    for i in 0..n {
        let c = codes.get(i).copied().unwrap_or(0);
        if c == 255 {
            out.push(inl_vals.get(ip).copied().unwrap_or(0));
            ip += 1;
        } else {
            out.push(d_vals.get(c as usize).copied().unwrap_or(0));
        }
    }
    out
}

// ---- Resident FmStore ----

pub struct FmStore {
    pub count: usize,
    pub club_count: usize,
    pub meta_json: Vec<u8>, // UTF-8 JSON dict of meta strings (tiny ~600 B)
    pub age_derived: bool,
    pub game_ymd: Option<(i32, u8, u8)>,
    pub use_rans: bool,
    pub min_pos_rating: u8,

    // Personality aliasing & DAG metadata
    pub pers_aliases: [i8; N_PERS], // >=0: attr_idx; -1: stored in non_alias_pers
    pub non_alias_pers: Vec<u8>,    // indices in 0..16
    pub dag_order: Vec<u8>,

    // Sparse & predictor metadata
    pub hgc_bin: bool,
    pub hgc_ext_n: u32,
    pub hgc_ids_n: u32,
    pub nat_exc_n: u32,
    pub rc_sparse_n: u32,
    pub rci_n: u32,
    pub lp_sparse: bool,
    pub lp_sparse_n: u32,
    pub avgr_sparse_n: u32,
    pub ga_sparse: bool,
    pub ga_sparse_n: u32,
    pub w_rc: [i16; 4],

    // Core compressed streams (all stored in Rust Vec<u8>!)
    pub cols: HashMap<String, Vec<u8>>,
    pub dicts: HashMap<String, Vec<u8>>,

    // Evictable derived DWRS/dev cache (dropped by release_caches!)
    pub derived_cols: HashMap<String, Vec<u8>>,
    pub derived_roles_nul: Vec<u8>,
    pub derived_sigs: HashMap<String, Vec<u8>>,

    // Embedded ultra-compressed full 56-field season stats (~90-120 KB) + ephemeral zero-idle SoA cache
    pub stats_block: Option<CompactStatsBlock>,
    pub stats_cache: Mutex<(u64, Option<Arc<StatsSoaCache>>)>,

    // Attached save club metadata (compressed single Vec<u8> ~150 KB idle RAM) + ephemeral zero-idle Clubs cache
    pub clubs_meta: Mutex<Option<Vec<u8>>>,
    pub club_colors: Mutex<Option<Vec<u8>>>,
    pub clubs_cache: Mutex<(u64, Option<Arc<ClubsCache>>)>,
}

pub struct PredecodedExport {
    // Core decoded arrays (decoded ONCE in parallel across 3 threads for export_sqlite!)
    pub uids: Vec<i64>,
    pub diffs: Vec<i64>,
    pub nf_raw: Vec<u8>,
    pub nr_raw: Vec<u8>,
    pub bdates: Vec<u16>,
    pub ci_all: Vec<u32>,
    pub cn_raw: Vec<u8>,
    pub cu_all: Vec<i64>,
    pub cr_all: Vec<i32>,
    pub nat_all: Vec<u32>,
    pub nat_raw: Vec<u8>,
    pub hgn_all: Vec<u32>,
    pub hgn_raw: Vec<u8>,
    pub vals_all: Vec<i64>,
    pub wwk_all: Vec<i64>,
    pub cends_all: Vec<u16>,
    pub sq_all: Vec<u32>,
    pub sq_raw: Vec<u8>,
    pub caps_all: Vec<u16>,
    pub apps_all: Vec<u16>,
    pub goals_all: Vec<u16>,
    pub assists_all: Vec<u16>,
    pub pcs_all: Vec<i16>,
    pub dp_all: Vec<i16>,
    pub gdp_all: Vec<i16>,
    pub pca_all: Vec<i16>,
    pub roles_raw: Vec<u8>,
    pub bip_r: Vec<u32>,
    pub bip_s: Vec<i16>,
    pub boop_r: Vec<u32>,
    pub boop_s: Vec<i16>,
    pub pip_r: Vec<u32>,
    pub pip_s: Vec<i16>,
    pub poop_r: Vec<u32>,
    pub poop_s: Vec<i16>,
    pub cas: Vec<u16>,
    pub ages_b: Vec<u8>,
    pub heights: Vec<u16>,
    pub lfoot: Vec<u8>,
    pub rfoot: Vec<u8>,
    pub pcols: Vec<Vec<u8>>,
    pub flags: Vec<u8>,
    pub rc: Vec<i32>,
    pub rh: Vec<i32>,
    pub rw: Vec<i32>,
    pub rb: Vec<i16>,
    pub pas_all: Vec<i16>,
    pub lp_all: Vec<i64>,
    pub rcn_all: Vec<i64>,
    pub avgr_all: Vec<i16>,
    pub skills: Vec<Option<Vec<u8>>>,
    pub dag_cols: Vec<Vec<u8>>,
    // Pre-decoded hgc & rci metadata so chunked export never re-decompresses them!
    pub hgc_modes: Vec<u8>,
    pub hgc_ids: Vec<u32>,
    pub hgc_ext_u: Vec<i64>,
    pub hgc_fb_idx: Vec<u32>,
    pub hgc_fb_raw: Vec<u8>,
    pub rci_has: Vec<u8>,
    pub rci_t_idxs: Vec<u32>,
    pub rci_t_raw: Vec<u8>,
}

impl FmStore {
    pub fn core_memory_bytes(&self) -> u64 {
        let mut tot = 0u64;
        for v in self.cols.values() {
            tot += v.len() as u64;
        }
        for v in self.dicts.values() {
            tot += v.len() as u64;
        }
        if let Some(ref sb) = self.stats_block {
            tot += sb.memory_bytes();
        }
        if let Ok(mg) = self.clubs_meta.lock() {
            if let Some(ref cm_bytes) = *mg {
                tot += cm_bytes.len() as u64;
            }
        }
        if let Ok(cg) = self.club_colors.lock() {
            if let Some(ref cc_bytes) = *cg {
                tot += cc_bytes.len() as u64;
            }
        }
        tot
    }

    pub fn stats_memory_bytes(&self) -> u64 {
        self.stats_block.as_ref().map(|b| b.memory_bytes()).unwrap_or(0)
    }

    pub fn total_memory_bytes(&self) -> u64 {
        let mut tot = self.core_memory_bytes();
        for v in self.derived_cols.values() {
            tot += v.len() as u64;
        }
        tot += self.derived_roles_nul.len() as u64;
        tot
    }

    pub fn release_stats_cache(&self) {
        if let Ok(mut g) = self.stats_cache.lock() {
            g.0 = g.0.wrapping_add(1);
            g.1 = None;
        }
    }

    pub fn release_clubs_cache(&self) {
        if let Ok(mut g) = self.clubs_cache.lock() {
            g.0 = g.0.wrapping_add(1);
            g.1 = None;
        }
    }

    pub fn set_clubs_meta_blob(&self, raw_blob: &[u8]) {
        let compressed = cm::compress_optimal(raw_blob);
        if let Ok(mut mg) = self.clubs_meta.lock() {
            *mg = Some(compressed);
        }
        self.release_clubs_cache();
    }

    pub fn has_clubs_meta(&self) -> bool {
        self.clubs_meta
            .lock()
            .map(|g| g.is_some())
            .unwrap_or(false)
    }

    pub fn set_club_colors_blob(&self, raw_blob: &[u8]) {
        let compressed = if raw_blob.len() >= 4 {
            Some(cm::compress_optimal(raw_blob))
        } else {
            None
        };
        if let Ok(mut cg) = self.club_colors.lock() {
            *cg = compressed;
        }
        self.release_clubs_cache();
    }

    pub fn get_club_colors_raw(&self) -> Vec<u8> {
        self.club_colors
            .lock()
            .ok()
            .and_then(|g| g.clone())
            .map(|comp| cm::decompress_optimal(&comp))
            .unwrap_or_default()
    }

    pub fn get_club_colors_map(&self) -> HashMap<i64, (u32, u32)> {
        let raw = self.get_club_colors_raw();
        crate::clubs::parse_club_colors_blob(&raw)
    }

    pub fn get_or_build_clubs_cache(&self) -> Arc<ClubsCache> {
        let gen = if let Ok(g) = self.clubs_cache.lock() {
            if let Some(ref c) = g.1 {
                return Arc::clone(c);
            }
            g.0
        } else {
            0
        };
        let meta_opt = self
            .clubs_meta
            .lock()
            .ok()
            .and_then(|g| g.clone())
            .and_then(|comp| {
                let raw = cm::decompress_optimal(&comp);
                ClubMetaBlock::parse(&raw).ok()
            });
        let built = ClubsCache::build(self, meta_opt.as_ref());
        if let Ok(mut g) = self.clubs_cache.lock() {
            if g.0 == gen && g.1.is_none() {
                g.1 = Some(Arc::clone(&built));
            }
        }
        built
    }

    pub fn get_or_build_stats_cache(&self) -> Arc<StatsSoaCache> {
        let gen = if let Ok(g) = self.stats_cache.lock() {
            if let Some(ref c) = g.1 {
                return Arc::clone(c);
            }
            g.0
        } else {
            0
        };
        let built = StatsSoaCache::build(self);
        if let Ok(mut g) = self.stats_cache.lock() {
            if g.0 == gen && g.1.is_none() {
                g.1 = Some(Arc::clone(&built));
            }
        }
        built
    }

    pub fn release_caches(&mut self) {
        self.derived_cols.clear();
        self.derived_cols.shrink_to_fit();
        self.derived_roles_nul.clear();
        self.derived_roles_nul.shrink_to_fit();
        self.derived_sigs.clear();
        self.derived_sigs.shrink_to_fit();
        self.release_stats_cache();
        self.release_clubs_cache();
    }

    fn col(&self, k: &str) -> &[u8] {
        self.cols.get(k).map(|v| v.as_slice()).unwrap_or(&[])
    }

    pub fn dec_dict(&self, k: &str) -> Vec<u8> {
        match self.dicts.get(k) {
            Some(v) if !v.is_empty() => cm::decompress_optimal(v),
            _ => Vec::new(),
        }
    }

    // ---- Decoders ----

    pub fn dec_name_first(&self) -> Vec<u8> {
        if self.count == 0 { return Vec::new(); }
        unpack_names_col(self.col("name_first"), self.count)
    }

    pub fn dec_name_rest(&self) -> Vec<u8> {
        if self.count == 0 { return Vec::new(); }
        unpack_names_col(self.col("name_rest"), self.count)
    }

    pub fn dec_names_pair(&self) -> (Vec<u8>, Vec<u8>) {
        if self.count == 0 { return (Vec::new(), Vec::new()); }
        std::thread::scope(|s| {
            let h1 = s.spawn(|| self.dec_name_first());
            let h2 = s.spawn(|| self.dec_name_rest());
            (h1.join().unwrap(), h2.join().unwrap())
        })
    }

    pub fn dec_uids(&self) -> Vec<i64> {
        if self.count == 0 { return Vec::new(); }
        unpack_i64_lanes(self.col("uid"), self.count, true)
    }

    pub fn dec_save_uid_diffs(&self) -> Vec<i64> {
        if self.count == 0 { return Vec::new(); }
        let b = self.col("save_uid_diff");
        if b.len() >= 2 && b[0] == 0xFE {
            unpack_i64_lanes(&b[2..], self.count, b[1] != 0)
        } else {
            unpack_i64_lanes(b, self.count, false)
        }
    }

    pub fn dec_flags(&self) -> Vec<u8> {
        if self.count == 0 { return Vec::new(); }
        let mut out = cm::decompress_optimal(self.col("flags"));
        out.resize(self.count, 0);
        out
    }

    pub fn dec_ca(&self) -> Vec<u16> {
        if self.count == 0 { return Vec::new(); }
        if !self.use_rans {
            return unpack_u16_transposed(&cm::decompress_optimal(self.col("ca")), self.count);
        }
        let raw = cm::decompress_optimal(self.col("ca"));
        let mut out: Vec<u16> = raw.into_iter().map(|b| b as u16).collect();
        out.resize(self.count, 0);
        for (i, v) in unpack_sparse_exc(self.col("ca_exc")) {
            if (i as usize) < out.len() {
                out[i as usize] = v as u16;
            }
        }
        out
    }

    pub fn dec_birth_date(&self, cas_opt: Option<&[u16]>) -> Vec<u16> {
        let n = self.count;
        if n == 0 { return Vec::new(); }
        if !self.use_rans {
            return unpack_u16_transposed(&cm::decompress_optimal(self.col("birth_date")), n);
        }
        let bh_blob = self.col("bdate_hi");
        let hi: Vec<u8> = if bh_blob.is_empty() {
            vec![0u8; n]
        } else {
            match bh_blob[0] {
                0 => {
                    let mut d = cm::decompress_optimal(&bh_blob[1..]);
                    let mut acc = 0u8;
                    for b in &mut d {
                        acc = acc.wrapping_add(*b);
                        *b = acc;
                    }
                    d
                }
                1 => cm::decompress_optimal(&bh_blob[1..]),
                _ => {
                    let ca_o;
                    let ca = match cas_opt { Some(c) => c, None => { ca_o = self.dec_ca(); &ca_o } };
                    let ctxs: Vec<u16> = ca.iter().map(|&c| (c / 25).min(7)).collect();
                    rans::unpack_rans_blob(&bh_blob[1..], &ctxs)
                }
            }
        };
        let lo = cm::decompress_optimal(self.col("bdate_lo"));
        let mut out = Vec::with_capacity(n);
        for i in 0..n {
            let l = lo.get(i).copied().unwrap_or(0) as u16;
            let h = hi.get(i).copied().unwrap_or(0) as u16;
            out.push(l | (h << 8));
        }
        out
    }

    pub fn dec_heights(&self, pcols_opt: Option<&[Vec<u8>]>) -> Vec<u16> {
        let n = self.count;
        if n == 0 { return Vec::new(); }
        if !self.use_rans {
            return unpack_u16_transposed(&cm::decompress_optimal(self.col("height_num")), n);
        }
        let pc_o;
        let pcols = match pcols_opt { Some(p) => p, None => { pc_o = self.dec_all_pos(); &pc_o } };
        let (regimes, _) = dag::compute_regimes_8(pcols, n);
        let ctxs: Vec<u16> = regimes.into_iter().map(|r| r as u16).collect();
        let h_off = rans::unpack_rans_blob(self.col("height_num"), &ctxs);
        let mut out: Vec<u16> = h_off.into_iter().map(|b| 100u16 + (b as u16)).collect();
        out.resize(n, 0);
        for (i, v) in unpack_sparse_exc(self.col("ht_exc")) {
            if (i as usize) < out.len() {
                out[i as usize] = v as u16;
            }
        }
        out
    }

    pub fn dec_u16(&self, key: &str) -> Vec<u16> {
        if self.count == 0 { return Vec::new(); }
        if key == "contract_end" {
            return unpack_u16_dict(self.col("contract_end"), self.count);
        }
        if key == "birth_date" {
            return self.dec_birth_date(None);
        }
        if key == "height_num" {
            return self.dec_heights(None);
        }
        unpack_u16_transposed(&cm::decompress_optimal(self.col(key)), self.count)
    }

    pub fn dec_i16(&self, key: &str) -> Vec<i16> {
        if self.count == 0 { return Vec::new(); }
        unpack_i16_transposed(&cm::decompress_optimal(self.col(key)), self.count)
    }

    pub fn dec_ages_bytes_with(&self, cas_opt: Option<&[u16]>, bdates_opt: Option<&[u16]>) -> Vec<u8> {
        if self.count == 0 { return Vec::new(); }
        if !self.age_derived || self.cols.contains_key("age") {
            let mut out = cm::decompress_optimal(self.col("age"));
            out.resize(self.count, 0xFF);
            return out;
        }
        if let Some((ry, rm, rd)) = self.game_ymd {
            let bd_o;
            let bd = match bdates_opt {
                Some(b) => b,
                None => { bd_o = self.dec_birth_date(cas_opt); &bd_o }
            };
            let mut out: Vec<u8> = bd.iter().map(|&b| age_from_bdate_u16(b, ry, rm, rd)).collect();
            out.resize(self.count, 0xFF);
            out
        } else {
            let mut out = cm::decompress_optimal(self.col("age"));
            out.resize(self.count, 0xFF);
            out
        }
    }

    pub fn dec_ages_bytes(&self) -> Vec<u8> {
        self.dec_ages_bytes_with(None, None)
    }

    pub fn dec_club_idxs(&self) -> Vec<u32> {
        unpack_idx_opt(self.col("club"), self.count)
    }

    pub fn dec_hgc_ids(&self) -> Vec<u32> {
        if self.hgc_ids_n == 0 { return Vec::new(); }
        unpack_idx_opt(self.col("hgc_ids"), self.hgc_ids_n as usize)
    }

    pub fn dec_club_uids(&self) -> Vec<i64> {
        if self.club_count == 0 { return Vec::new(); }
        unpack_delta_varint(&cm::decompress_optimal(self.col("club_uids_d")), self.club_count)
    }

    pub fn dec_club_reps(&self) -> Vec<i32> {
        if self.club_count == 0 { return Vec::new(); }
        let q = cm::decompress_optimal(self.col("club_reps_d"));
        let mut out: Vec<i32> = q.into_iter().map(|b| if b == 255 { INT32_NONE } else { (b as i32) * 50 }).collect();
        out.resize(self.club_count, INT32_NONE);
        for (ci, v) in unpack_sparse_exc(self.col("club_reps_exc")) {
            if (ci as usize) < out.len() {
                out[ci as usize] = v;
            }
        }
        out
    }

    pub fn dec_nation_idxs(&self) -> Vec<u32> {
        let n = self.count;
        if n == 0 { return Vec::new(); }
        let ci = self.dec_club_idxs();
        let dom = if self.club_count > 0 {
            unpack_idx_arr(&cm::decompress_optimal(self.col("club_dom_nat")), self.club_count)
        } else {
            Vec::new()
        };
        let is_dom = cm::decompress_optimal(self.col("nat_is_dom"));
        let exc = if self.nat_exc_n > 0 {
            unpack_idx_opt(self.col("nat_exc"), self.nat_exc_n as usize)
        } else {
            Vec::new()
        };
        let mut out = Vec::with_capacity(n);
        let mut ep = 0usize;
        for i in 0..n {
            if is_dom.get(i).copied().unwrap_or(0) != 0 {
                let c_idx = ci.get(i).copied().unwrap_or(0) as usize;
                out.push(dom.get(c_idx).copied().unwrap_or(0));
            } else {
                out.push(exc.get(ep).copied().unwrap_or(0));
                ep += 1;
            }
        }
        out
    }

    pub fn dec_value_num(&self, cas_opt: Option<&[u16]>) -> Vec<i64> {
        let blob = self.col("value_num");
        if self.count == 0 { return Vec::new(); }
        if blob.is_empty() { return vec![-1i64; self.count]; }
        if blob[0] == 4 {
            let ca_o;
            let ca = match cas_opt { Some(c) => c, None => { ca_o = self.dec_ca(); &ca_o } };
            let ctxs: Vec<u16> = (0..self.count).map(|i| (ca.get(i).copied().unwrap_or(0) / 16).min(12)).collect();
            return unpack_int_adaptive_ctx(blob, self.count, &ctxs);
        }
        unpack_int_adaptive(blob, self.count)
    }

    pub fn dec_wage_wk_num(&self, cas_opt: Option<&[u16]>, flags_opt: Option<&[u8]>) -> Vec<i64> {
        let blob = self.col("wage_wk_num");
        if self.count == 0 { return Vec::new(); }
        if blob.is_empty() { return vec![0i64; self.count]; }
        if blob[0] == 4 {
            let ca_o;
            let ca = match cas_opt { Some(c) => c, None => { ca_o = self.dec_ca(); &ca_o } };
            let fl_o;
            let fl = match flags_opt { Some(f) => f, None => { fl_o = self.dec_flags(); &fl_o } };
            let ctxs: Vec<u16> = (0..self.count)
                .map(|i| {
                    if (fl.get(i).copied().unwrap_or(0) & FLAG_IS_FREE) != 0 {
                        0
                    } else {
                        1 + (ca.get(i).copied().unwrap_or(0) / 16).min(12)
                    }
                })
                .collect();
            return unpack_int_adaptive_ctx(blob, self.count, &ctxs);
        }
        unpack_int_adaptive(blob, self.count)
    }

    pub fn dec_rc_num(&self, flags_opt: Option<&[u8]>) -> Vec<i64> {
        let n = self.count;
        let mut out = vec![-1i64; n];
        if self.rc_sparse_n == 0 {
            return out;
        }
        let f_owned;
        let fb = match flags_opt {
            Some(f) => f,
            None => { f_owned = self.dec_flags(); &f_owned }
        };
        let sp = unpack_int_adaptive(self.col("rc_num"), self.rc_sparse_n as usize);
        let mut sp_i = 0usize;
        for i in 0..n {
            if (fb.get(i).copied().unwrap_or(FLAG_RC_NONE) & FLAG_RC_NONE) == 0 {
                out[i] = sp.get(sp_i).copied().unwrap_or(-1);
                sp_i += 1;
            }
        }
        out
    }

    pub fn dec_loan_parent(&self, flags_opt: Option<&[u8]>) -> Vec<i64> {
        let n = self.count;
        if !self.lp_sparse {
            return unpack_int_adaptive(self.col("loan_parent"), n);
        }
        let mut out = vec![INT64_NONE; n];
        if self.lp_sparse_n == 0 {
            return out;
        }
        let f_owned;
        let fb = match flags_opt {
            Some(f) => f,
            None => { f_owned = self.dec_flags(); &f_owned }
        };
        let sp = unpack_int_adaptive(self.col("loan_parent"), self.lp_sparse_n as usize);
        let mut sp_i = 0usize;
        for i in 0..n {
            if (fb.get(i).copied().unwrap_or(0) & FLAG_ON_LOAN) != 0 {
                out[i] = sp.get(sp_i).copied().unwrap_or(INT64_NONE);
                sp_i += 1;
            }
        }
        out
    }

    pub fn dec_avg_rating(&self, flags_opt: Option<&[u8]>) -> Vec<i16> {
        let n = self.count;
        let mut out = vec![0i16; n];
        if self.avgr_sparse_n == 0 {
            return out;
        }
        let f_owned;
        let fb = match flags_opt {
            Some(f) => f,
            None => { f_owned = self.dec_flags(); &f_owned }
        };
        let sp = unpack_i16_transposed(&cm::decompress_optimal(self.col("avg_rating")), self.avgr_sparse_n as usize);
        let mut sp_i = 0usize;
        for i in 0..n {
            if (fb.get(i).copied().unwrap_or(FLAG_AVGR_NONE) & FLAG_AVGR_NONE) == 0 {
                out[i] = sp.get(sp_i).copied().unwrap_or(0);
                sp_i += 1;
            }
        }
        out
    }

    pub fn dec_goals_or_assists(&self, key: &str, apps_opt: Option<&[u16]>) -> Vec<u16> {
        if !self.ga_sparse {
            return self.dec_u16(key);
        }
        let n = self.count;
        let mut out = vec![0u16; n];
        if self.ga_sparse_n == 0 {
            return out;
        }
        let a_owned;
        let ap = match apps_opt {
            Some(a) => a,
            None => { a_owned = self.dec_u16("apps"); &a_owned }
        };
        let sp = unpack_u16_transposed(&cm::decompress_optimal(self.col(key)), self.ga_sparse_n as usize);
        let mut sp_i = 0usize;
        for i in 0..n {
            if ap.get(i).copied().unwrap_or(0) > 0 {
                out[i] = sp.get(sp_i).copied().unwrap_or(0);
                sp_i += 1;
            }
        }
        out
    }

    pub fn dec_feet(&self) -> (Vec<u8>, Vec<u8>) {
        let n = self.count;
        if n == 0 {
            return (Vec::new(), Vec::new());
        }
        if !self.use_rans {
            let mut lf = cm::decompress_optimal(self.col("left_foot"));
            let mut rf = cm::decompress_optimal(self.col("right_foot"));
            lf.resize(n, 0);
            rf.resize(n, 0);
            return (lf, rf);
        }
        let zctx = vec![0u16; n];
        let mut rf = rans::unpack_rans_blob(self.col("right_foot"), &zctx);
        rf.resize(n, 0);
        let lf_ctxs: Vec<u16> = rf.iter().map(|&rv| if rv == 20 { 5 } else { (rv >> 2) as u16 }).collect();
        let mut lf = rans::unpack_rans_blob(self.col("left_foot"), &lf_ctxs);
        lf.resize(n, 0);
        for (i, v) in unpack_sparse_exc(self.col("rf_exc")) {
            if (i as usize) < rf.len() {
                rf[i as usize] = v as u8;
            }
        }
        for (i, v) in unpack_sparse_exc(self.col("lf_exc")) {
            if (i as usize) < lf.len() {
                lf[i as usize] = v as u8;
            }
        }
        (lf, rf)
    }

    pub fn dec_pa(&self, cas_opt: Option<&[u16]>, ages_opt: Option<&[u8]>) -> Vec<i16> {
        let n = self.count;
        if n == 0 { return Vec::new(); }
        let ca_owned;
        let ca = match cas_opt { Some(c) => c, None => { ca_owned = self.dec_ca(); &ca_owned } };
        if !self.use_rans {
            let diffs = self.dec_i16("pa_diff");
            return (0..n)
                .map(|i| {
                    let d = diffs.get(i).copied().unwrap_or(INT16_NONE);
                    if d == INT16_NONE { -1 } else { (ca.get(i).copied().unwrap_or(0) as i16).wrapping_add(d) }
                })
                .collect();
        }
        let ag_owned;
        let ag = match ages_opt { Some(a) => a, None => { ag_owned = self.dec_ages_bytes(); &ag_owned } };
        let pa_ctxs: Vec<u16> = (0..n).map(|i| {
            let ab = ag.get(i).copied().unwrap_or(0xFF);
            if ab == 0xFF { 11 } else { (((ab as i32 - 15) >> 1).clamp(0, 11)) as u16 }
        }).collect();
        let pa_syms = rans::unpack_rans_blob(self.col("pa_diff"), &pa_ctxs);
        let mut out = vec![-1i16; n];
        for i in 0..n {
            let s = pa_syms.get(i).copied().unwrap_or(128);
            if s != 128 {
                out[i] = (ca.get(i).copied().unwrap_or(0) as i16).wrapping_add(s as i16);
            }
        }
        for (i, d) in unpack_sparse_exc(self.col("pa_exc")) {
            let iu = i as usize;
            if iu < n {
                out[iu] = (ca.get(iu).copied().unwrap_or(0) as i16).wrapping_add(d as i16);
            }
        }
        out
    }

    pub fn dec_rep_current(&self, cas_opt: Option<&[u16]>, ages_opt: Option<&[u8]>) -> (Vec<i32>, Vec<u8>) {
        let n = self.count;
        if n == 0 { return (Vec::new(), Vec::new()); }
        if !self.use_rans {
            let rc = unpack_i32_transposed(&cm::decompress_optimal(self.col("rep_current")), n);
            let rc_q: Vec<u8> = rc.iter().map(|&v| if v == INT32_NONE { 201 } else { (v / 50).clamp(0, 200) as u8 }).collect();
            return (rc, rc_q);
        }
        let ca_owned;
        let ca = match cas_opt { Some(c) => c, None => { ca_owned = self.dec_ca(); &ca_owned } };
        let ag_owned;
        let ag = match ages_opt { Some(a) => a, None => { ag_owned = self.dec_ages_bytes(); &ag_owned } };
        let ci = self.dec_club_idxs();
        let crep_q = if self.club_count > 0 { cm::decompress_optimal(self.col("club_reps_d")) } else { Vec::new() };
        let [w0, w1, w2, w3] = self.w_rc;
        let (w0, w1, w2, w3) = (w0 as i32, w1 as i32, w2 as i32, w3 as i32);
        let rc_ctxs: Vec<u16> = (0..n).map(|i| (ca.get(i).copied().unwrap_or(0) / 25).min(7)).collect();
        let rc_res = rans::unpack_rans_blob(self.col("rep_current"), &rc_ctxs);
        let mut out = vec![INT32_NONE; n];
        let mut rc_q = vec![201u8; n];
        let has_c = self.club_count > 0 && !crep_q.is_empty();
        for i in 0..n {
            let d = rc_res.get(i).copied().unwrap_or(255);
            if d == 255 {
                continue;
            }
            let c_rep_b = if has_c { crep_q.get(ci[i] as usize).copied().unwrap_or(255) } else { 255 };
            let cr = if c_rep_b == 255 { 0 } else { c_rep_b as i32 };
            let ab = ag.get(i).copied().unwrap_or(0xFF);
            let an = if ab == 0xFF { 25 } else { ab as i32 };
            let pr = ((w0 + w1 * (ca.get(i).copied().unwrap_or(0) as i32) + w2 * cr + w3 * an + 128) >> 8).clamp(0, 200);
            let q = pr + (d as i32 - 127);
            rc_q[i] = q.clamp(0, 200) as u8;
            out[i] = q * 50;
        }
        for (i, v) in unpack_sparse_exc(self.col("rc_exc")) {
            let iu = i as usize;
            if iu < n {
                out[iu] = v;
                rc_q[iu] = if v == INT32_NONE { 201 } else { (v / 50).clamp(0, 200) as u8 };
            }
        }
        (out, rc_q)
    }

    pub fn dec_rep_home(&self, rc_q_opt: Option<&[u8]>) -> Vec<i32> {
        let n = self.count;
        if n == 0 { return Vec::new(); }
        if !self.use_rans {
            return unpack_i32_transposed(&cm::decompress_optimal(self.col("rep_home")), n);
        }
        let q_owned;
        let rc_q = match rc_q_opt { Some(q) => q, None => { q_owned = self.dec_rep_current(None, None).1; &q_owned } };
        let rh_ctxs: Vec<u16> = (0..n).map(|i| {
            let q = rc_q.get(i).copied().unwrap_or(201);
            if q > 200 { 7 } else { ((q / 25).min(7)) as u16 }
        }).collect();
        let rh_res = rans::unpack_rans_blob(self.col("rep_home"), &rh_ctxs);
        let mut out = vec![INT32_NONE; n];
        for i in 0..n {
            let d = rh_res.get(i).copied().unwrap_or(255);
            let q = rc_q.get(i).copied().unwrap_or(201);
            if d != 255 && q <= 200 {
                out[i] = ((q as i32) + (d as i32 - 127)) * 50;
            }
        }
        for (i, v) in unpack_sparse_exc(self.col("rh_exc")) {
            if (i as usize) < n {
                out[i as usize] = v;
            }
        }
        out
    }

    pub fn dec_rep_world(&self, rc_q_opt: Option<&[u8]>) -> Vec<i32> {
        let n = self.count;
        if n == 0 { return Vec::new(); }
        if !self.use_rans {
            return unpack_i32_transposed(&cm::decompress_optimal(self.col("rep_world")), n);
        }
        let q_owned;
        let rc_q = match rc_q_opt { Some(q) => q, None => { q_owned = self.dec_rep_current(None, None).1; &q_owned } };
        let rw_ctxs: Vec<u16> = (0..n).map(|i| {
            let q = rc_q.get(i).copied().unwrap_or(201);
            if q > 200 { 20 } else { ((q / 10).min(19)) as u16 }
        }).collect();
        let rw_syms = rans::unpack_rans_blob(self.col("rep_world"), &rw_ctxs);
        let mut out = vec![INT32_NONE; n];
        for i in 0..n {
            let s = rw_syms.get(i).copied().unwrap_or(201);
            if s <= 200 {
                out[i] = (s as i32) * 50;
            }
        }
        for (i, v) in unpack_sparse_exc(self.col("rw_exc")) {
            if (i as usize) < n {
                out[i as usize] = v;
            }
        }
        out
    }

    pub fn dec_rep_bucket(&self, cas_opt: Option<&[u16]>) -> Vec<i16> {
        let n = self.count;
        if n == 0 { return Vec::new(); }
        if !self.use_rans {
            let b = cm::decompress_optimal(self.col("rep_bucket"));
            let mut out: Vec<i16> = b.into_iter().map(|v| {
                let s = v as i8;
                if s == INT8_NONE { INT16_NONE } else { s as i16 }
            }).collect();
            out.resize(n, INT16_NONE);
            return out;
        }
        let ca_owned;
        let ca = match cas_opt { Some(c) => c, None => { ca_owned = self.dec_ca(); &ca_owned } };
        let rb_ctxs: Vec<u16> = (0..n).map(|i| (ca.get(i).copied().unwrap_or(0) / 10).min(19)).collect();
        let rb_syms = rans::unpack_rans_blob(self.col("rep_bucket"), &rb_ctxs);
        let mut out: Vec<i16> = rb_syms.into_iter().map(|s| if s == 128 { INT16_NONE } else { s as i16 }).collect();
        out.resize(n, INT16_NONE);
        for (i, v) in unpack_sparse_exc(self.col("rb_exc")) {
            if (i as usize) < n {
                out[i as usize] = if v == INT8_NONE as i32 { INT16_NONE } else { v as i16 };
            }
        }
        out
    }

    pub fn dec_pos_col(&self, k: usize) -> Vec<u8> {
        let mut all = self.dec_all_pos();
        if k < all.len() { all.swap_remove(k) } else { vec![1u8; self.count] }
    }

    pub fn dec_all_pos(&self) -> Vec<Vec<u8>> {
        let n = self.count;
        if n == 0 {
            return vec![Vec::new(); 14];
        }
        if !self.use_rans {
            return (0..14).map(|k| {
                let mut v = cm::decompress_optimal(self.col(&format!("pos_{k}")));
                v.resize(n, 1);
                v
            }).collect();
        }
        let m_blob = self.col("pos_mask");
        let mut pos_bits: Vec<Vec<u8>> = vec![vec![0u8; n]; 14];
        if m_blob.len() < 10 {
            return pos_bits;
        }
        if m_blob[0] == 0xFF && m_blob[1] == 0x01 {
            // FMCS09 fast unique-mask dictionary mode! (10x faster decode + ~20 KB smaller)
            let n_uniq = u32::from_le_bytes(m_blob[2..6].try_into().unwrap()) as usize;
            let l_tbl = u32::from_le_bytes(m_blob[6..10].try_into().unwrap()) as usize;
            if 10usize.saturating_add(l_tbl) > m_blob.len() {
                return pos_bits;
            }
            let tbl_raw = cm::decompress_optimal(&m_blob[10..10 + l_tbl]);
            let uniq_masks: Vec<u16> = unpack_delta_varint(&tbl_raw, n_uniq).into_iter().map(|v| v as u16).collect();
            let ids = unpack_idx_opt(&m_blob[10 + l_tbl..], n);
            for i in 0..n {
                let id = ids.get(i).copied().unwrap_or(0) as usize;
                let mut m = uniq_masks.get(id).copied().unwrap_or(0) & 0x3FFF;
                while m != 0 {
                    let k = m.trailing_zeros() as usize;
                    pos_bits[k][i] = 1;
                    m &= m - 1;
                }
            }
        } else {
            let n_syms = u16::from_le_bytes([m_blob[0], m_blob[1]]) as usize;
            let n_ctx = u16::from_le_bytes([m_blob[2], m_blob[3]]) as usize;
            let n_act = u16::from_le_bytes([m_blob[4], m_blob[5]]) as usize;
            let t_len = u32::from_le_bytes(m_blob[6..10].try_into().unwrap()) as usize;
            let mut off = 10usize;
            if off.saturating_add(n_act.saturating_mul(2)).saturating_add(t_len).saturating_add(4) > m_blob.len() {
                return pos_bits;
            }
            let mut active = Vec::with_capacity(n_act);
            for _ in 0..n_act {
                active.push(u16::from_le_bytes([m_blob[off], m_blob[off + 1]]));
                off += 2;
            }
            let active_freqs = rans::unpack_freq_tables(&m_blob[off..off + t_len], n_act, n_syms);
            off += t_len;
            let stream = &m_blob[off..];
            if stream.len() < 4 {
                return pos_bits;
            }
            let (c_off_map, lut) = rans::build_packed_lut(&active, &active_freqs, n_syms, n_ctx);

            let mut state: u32 = u32::from_be_bytes([stream[0], stream[1], stream[2], stream[3]]);
            let mut pos_s = 4usize;
            let mut ctx_off = 0usize;
            let s_len = stream.len();

            for &(k, parents) in &POS_CHAIN {
                let mut out_k = vec![0u8; n];
                if parents.is_empty() {
                    let c_base_k = c_off_map.get(ctx_off).copied().unwrap_or(0);
                    for i in 0..n {
                        let e = lut.get(c_base_k + (state & rans::PROB_MASK) as usize).copied().unwrap_or(0);
                        out_k[i] = (e & 0xFF) as u8;
                        state = (((e >> 8) & 0xFFF) + 1) * (state >> rans::PROB_BITS) + (e >> 20);
                        while state < rans::RANS_L && pos_s < s_len {
                            state = (state << 8) | (stream[pos_s] as u32);
                            pos_s += 1;
                        }
                    }
                } else {
                    for i in 0..n {
                        let mut cm_b = 0usize;
                        for (pi_k, &pk) in parents.iter().enumerate() {
                            if pos_bits[pk][i] != 0 {
                                cm_b |= 1usize << pi_k;
                            }
                        }
                        let c_base = c_off_map.get(ctx_off + cm_b).copied().unwrap_or(0);
                        let e = lut.get(c_base + (state & rans::PROB_MASK) as usize).copied().unwrap_or(0);
                        out_k[i] = (e & 0xFF) as u8;
                        state = (((e >> 8) & 0xFFF) + 1) * (state >> rans::PROB_BITS) + (e >> 20);
                        while state < rans::RANS_L && pos_s < s_len {
                            state = (state << 8) | (stream[pos_s] as u32);
                            pos_s += 1;
                        }
                    }
                }
                pos_bits[k] = out_k;
                ctx_off += 1usize << parents.len();
            }
        }

        let mut n_act_p = vec![0u8; n];
        for k in 0..14 {
            let pb = &pos_bits[k];
            for i in 0..n {
                n_act_p[i] = n_act_p[i].saturating_add(if pb[i] != 0 { 1 } else { 0 });
            }
        }
        let mut v_ctxs: Vec<u16> = Vec::new();
        for k in 0..14 {
            let pb = &pos_bits[k];
            let k5 = (k * 5) as u16;
            for i in 0..n {
                if pb[i] != 0 {
                    let na = n_act_p[i].saturating_sub(1).min(4) as u16;
                    v_ctxs.push(k5 + na);
                }
            }
        }
        let v_syms = if v_ctxs.is_empty() { Vec::new() } else { rans::unpack_rans_blob(self.col("pos_vals"), &v_ctxs) };

        let mut out_pos = vec![vec![1u8; n]; 14];
        let mut vp = 0usize;
        for k in 0..14 {
            let pb = &pos_bits[k];
            let ok = &mut out_pos[k];
            for i in 0..n {
                if pb[i] != 0 {
                    ok[i] = v_syms.get(vp).copied().unwrap_or(0).saturating_add(2);
                    vp += 1;
                }
            }
        }
        for (flat_i, v) in unpack_sparse_exc(self.col("pos_exc")) {
            let f = flat_i as usize;
            let k = f / n;
            let i = f % n;
            if k < 14 {
                out_pos[k][i] = v as u8;
            }
        }
        out_pos
    }

    pub fn dec_pos_masks(&self, min_pos_opt: Option<u8>, pcols_opt: Option<&[Vec<u8>]>) -> Vec<u16> {
        let mp = min_pos_opt.unwrap_or(self.min_pos_rating);
        let p_owned;
        let pcols = match pcols_opt { Some(p) => p, None => { p_owned = self.dec_all_pos(); &p_owned } };
        let mut masks = vec![0u16; self.count];
        for k in 0..14 {
            let col = &pcols[k];
            let bit = 1u16 << k;
            for i in 0..self.count {
                if col[i] >= mp {
                    masks[i] |= bit;
                }
            }
        }
        masks
    }

    pub fn dec_skills_all(&self, flags_opt: Option<&[u8]>, cas_opt: Option<&[u16]>, pcols_opt: Option<&[Vec<u8>]>) -> Vec<Option<Vec<u8>>> {
        let n = self.count;
        if n == 0 { return Vec::new(); }
        let f_owned;
        let fb = match flags_opt { Some(f) => f, None => { f_owned = self.dec_flags(); &f_owned } };
        if !self.use_rans {
            let raw = cm::decompress_optimal(self.col("skill_ids"));
            let mut out = vec![None; n];
            let mut off = 0usize;
            for i in 0..n {
                if off >= raw.len() {
                    break;
                }
                let slen = raw[off] as usize;
                off += 1;
                if (fb.get(i).copied().unwrap_or(FLAG_SKILLS_NONE) & FLAG_SKILLS_NONE) == 0 {
                    if off.saturating_add(slen) <= raw.len() {
                        out[i] = Some(raw[off..off + slen].to_vec());
                        off += slen;
                    } else {
                        out[i] = Some(Vec::new());
                        off = raw.len();
                    }
                }
            }
            return out;
        }
        let ca_owned;
        let ca = match cas_opt { Some(c) => c, None => { ca_owned = self.dec_ca(); &ca_owned } };
        let p_owned;
        let pcols = match pcols_opt { Some(p) => p, None => { p_owned = self.dec_all_pos(); &p_owned } };
        let (regimes, _) = dag::compute_regimes_8(pcols, n);
        let mut lctx: Vec<u16> = Vec::new();
        for i in 0..n {
            if (fb.get(i).copied().unwrap_or(FLAG_SKILLS_NONE) & FLAG_SKILLS_NONE) == 0 {
                lctx.push((ca.get(i).copied().unwrap_or(0) / 20).min(9));
            }
        }
        let lens = if lctx.is_empty() { Vec::new() } else { rans::unpack_rans_blob(self.col("sk_lens"), &lctx) };
        let len_esc = if self.cols.contains_key("sk_len_esc") { cm::decompress_optimal(self.col("sk_len_esc")) } else { Vec::new() };
        let mut exact_lens = vec![0u8; lctx.len()];
        let mut tctx: Vec<u16> = Vec::new();
        let mut ep = 0usize;
        let mut lp_i = 0usize;
        for i in 0..n {
            if (fb.get(i).copied().unwrap_or(FLAG_SKILLS_NONE) & FLAG_SKILLS_NONE) != 0 {
                continue;
            }
            let mut sl = lens.get(lp_i).copied().unwrap_or(0);
            if sl == 15 {
                sl = len_esc.get(ep).copied().unwrap_or(0);
                ep += 1;
            }
            if lp_i < exact_lens.len() {
                exact_lens[lp_i] = sl;
            }
            lp_i += 1;
            if sl > 0 {
                let reg_ctx = (regimes.get(i).copied().unwrap_or(0) as u16).min(7);
                for _ in 0..sl {
                    tctx.push(reg_ctx);
                }
            }
        }
        let tids = if tctx.is_empty() { Vec::new() } else { rans::unpack_rans_blob(self.col("sk_tids"), &tctx) };
        let mut out = vec![None; n];
        let mut lp_i = 0usize;
        let mut tp_i = 0usize;
        for i in 0..n {
            if (fb.get(i).copied().unwrap_or(FLAG_SKILLS_NONE) & FLAG_SKILLS_NONE) != 0 {
                continue;
            }
            let sl = exact_lens.get(lp_i).copied().unwrap_or(0) as usize;
            lp_i += 1;
            if tp_i.saturating_add(sl) <= tids.len() {
                out[i] = Some(tids[tp_i..tp_i + sl].to_vec());
                tp_i += sl;
            } else {
                out[i] = Some(Vec::new());
            }
        }
        out
    }

    pub fn dec_dag_targets(
        &self,
        needed_mask: &[bool],
        cas_opt: Option<&[u16]>,
        ages_opt: Option<&[u8]>,
        heights_opt: Option<&[u16]>,
        feet_opt: Option<(&[u8], &[u8])>,
        pcols_opt: Option<&[Vec<u8>]>,
    ) -> Vec<Option<Vec<u8>>> {
        let n = self.count;
        let n_targets = ATTR_VEC_LEN + self.non_alias_pers.len();
        if !self.use_rans {
            let mut out = vec![None; n_targets];
            for ti in 0..n_targets {
                if ti < needed_mask.len() && needed_mask[ti] {
                    let mut col = if ti < ATTR_VEC_LEN {
                        cm::decompress_optimal(self.col(&format!("a_{ti}")))
                    } else {
                        let pi = self.non_alias_pers[ti - ATTR_VEC_LEN];
                        cm::decompress_optimal(self.col(&format!("p_{pi}")))
                    };
                    col.resize(n, 0);
                    out[ti] = Some(col);
                }
            }
            return out;
        }
        let ca_o; let ca = match cas_opt { Some(x) => x, None => { ca_o = self.dec_ca(); &ca_o } };
        let ag_o; let ag = match ages_opt { Some(x) => x, None => { ag_o = self.dec_ages_bytes_with(Some(ca), None); &ag_o } };
        let ages_num: Vec<u8> = ag.iter().map(|&b| if b == 0xFF { 25 } else { b }).collect();
        let pc_o; let pcols = match pcols_opt { Some(x) => x, None => { pc_o = self.dec_all_pos(); &pc_o } };
        let ht_o; let ht = match heights_opt { Some(x) => x, None => { ht_o = self.dec_heights(Some(pcols)); &ht_o } };
        let ft_o; let (lf, rf) = match feet_opt { Some(x) => x, None => { ft_o = self.dec_feet(); (ft_o.0.as_slice(), ft_o.1.as_slice()) } };

        let mut streams: Vec<Vec<u8>> = Vec::with_capacity(n_targets);
        for ti in 0..n_targets {
            streams.push(self.col(&format!("d_{ti}")).to_vec());
        }
        let exc = unpack_sparse_exc(self.col("dag_exc"));
        dag::decode_dag_targets(
            n, n_targets, &self.dag_order, self.col("dag_weights"), self.col("dag_tables"),
            &streams, &exc, needed_mask, ca, &ages_num, ht, lf, rf, pcols,
        )
    }

    pub fn dec_attr_col(&self, aidx: usize) -> Vec<u8> {
        if aidx >= ATTR_VEC_LEN {
            return vec![0u8; self.count];
        }
        let n_targets = ATTR_VEC_LEN + self.non_alias_pers.len();
        let mut mask = vec![false; n_targets];
        mask[aidx] = true;
        self.dec_dag_targets(&mask, None, None, None, None, None)[aidx]
            .take()
            .unwrap_or_else(|| vec![0u8; self.count])
    }

    pub fn dec_pers_col(&self, pidx: usize) -> Vec<u8> {
        if pidx >= N_PERS {
            return vec![0u8; self.count];
        }
        let ai = self.pers_aliases[pidx];
        if ai >= 0 {
            return self.dec_attr_col(ai as usize);
        }
        let Some(pos) = self.non_alias_pers.iter().position(|&p| p as usize == pidx) else {
            return vec![0u8; self.count];
        };
        let ti = ATTR_VEC_LEN + pos;
        let n_targets = ATTR_VEC_LEN + self.non_alias_pers.len();
        let mut mask = vec![false; n_targets];
        mask[ti] = true;
        self.dec_dag_targets(&mask, None, None, None, None, None)[ti]
            .take()
            .unwrap_or_else(|| vec![0u8; self.count])
    }

    pub fn dec_derived_i16(&self, key: &str) -> Vec<i16> {
        let default = if key.contains("score") { SCORE_NONE } else { DEV_NONE };
        match self.derived_cols.get(key) {
            Some(b) if !b.is_empty() => unpack_i16_transposed(&cm::decompress_optimal(b), self.count),
            _ => vec![default; self.count],
        }
    }

    // ---- Fast native parallel PlayerSlab builder (~8-10ms, 0 Python RAM!) ----

    pub fn build_slab_into(
        &self,
        out_attr: &mut [u8],
        out_pos: &mut [u8],
        out_dev: &mut [u8],
        out_age_known: &mut [u8],
        out_dense: &mut [u8],
    ) {
        let n = self.count;
        if n == 0
            || out_attr.len() < n.saturating_mul(ATTR_VEC_LEN)
            || out_pos.len() < n.saturating_mul(14)
            || out_dev.len() < n.saturating_mul(28)
            || out_age_known.len() < n
            || out_dense.len() < n
        {
            return;
        }
        let (cas, ages_b, pcols, heights, lf, rf, pas, pcs, flags_b) = std::thread::scope(|s| {
            let h_pos = s.spawn(|| {
                let pc = self.dec_all_pos();
                let ht = self.dec_heights(Some(&pc));
                (pc, ht)
            });
            let h_ft = s.spawn(|| (self.dec_feet(), self.dec_i16("pc_raw"), self.dec_flags()));
            let cas = self.dec_ca();
            let ages_b = self.dec_ages_bytes_with(Some(&cas), None);
            let pas = self.dec_pa(Some(&cas), Some(&ages_b));
            let (pcols, heights) = h_pos.join().unwrap();
            let ((lf, rf), pcs, flags_b) = h_ft.join().unwrap();
            (cas, ages_b, pcols, heights, lf, rf, pas, pcs, flags_b)
        });

        // Need all 54 attrs + 9 dev personality cols (0..9: prof, amb, pres, det, wr, nf, inj, cons, imp_m)
        let n_targets = ATTR_VEC_LEN + self.non_alias_pers.len();
        let mut mask = vec![false; n_targets];
        for k in 0..ATTR_VEC_LEN { mask[k] = true; }
        for pidx in 0..9 {
            if self.pers_aliases[pidx] < 0 {
                if let Some(pos) = self.non_alias_pers.iter().position(|&p| p as usize == pidx) {
                    mask[ATTR_VEC_LEN + pos] = true;
                }
            }
        }
        let dec = self.dec_dag_targets(
            &mask, Some(&cas), Some(&ages_b), Some(&heights), Some((&lf, &rf)), Some(&pcols),
        );

        // Transpose attrs into row-major out_attr (n * 54) and track dense_attr
        let zeros = vec![0u8; n];
        out_dense.fill(1u8);
        for k in 0..ATTR_VEC_LEN {
            let col = dec.get(k).and_then(|o| o.as_deref()).unwrap_or(&zeros);
            for i in 0..n {
                let v = col.get(i).copied().unwrap_or(0);
                out_attr[i * ATTR_VEC_LEN + k] = v;
                if v == 0 {
                    out_dense[i] = 0;
                }
            }
        }
        // Transpose pos into row-major out_pos (n * 14)
        for k in 0..14 {
            let col = &pcols[k];
            for i in 0..n {
                out_pos[i * 14 + k] = col.get(i).copied().unwrap_or(1);
            }
        }

        let get_p = |pidx: usize| -> &[u8] {
            let ai = self.pers_aliases[pidx];
            if ai >= 0 {
                dec.get(ai as usize).and_then(|o| o.as_deref()).unwrap_or(&zeros)
            } else if let Some(pos) = self.non_alias_pers.iter().position(|&p| p as usize == pidx) {
                dec.get(ATTR_VEC_LEN + pos).and_then(|o| o.as_deref()).unwrap_or(&zeros)
            } else {
                &zeros
            }
        };
        let p_prof = get_p(0);
        let p_amb = get_p(1);
        let p_pres = get_p(2);
        let p_det = get_p(3);
        let p_wr = get_p(4);
        let p_nf = get_p(5);
        let p_inj = get_p(6);
        let p_cons = get_p(7);
        let p_imp = get_p(8);

        for i in 0..n {
            let ab = ages_b[i];
            let age_i: i16 = if ab == 0xFF {
                out_age_known[i] = 0;
                -1
            } else {
                out_age_known[i] = 1;
                ab as i16
            };
            let vals: [i16; 14] = [
                cas[i] as i16,
                pas[i],
                pcs[i],
                age_i,
                if (flags_b[i] & FLAG_PERS_KNOWN) != 0 { 1 } else { 0 },
                p_prof[i] as i16,
                p_amb[i] as i16,
                p_pres[i] as i16,
                p_det[i] as i16,
                p_wr[i] as i16,
                p_nf[i] as i16,
                p_inj[i] as i16,
                p_cons[i] as i16,
                p_imp[i] as i16,
            ];
            let base = i * 28;
            for (j, &v) in vals.iter().enumerate() {
                let b = v.to_le_bytes();
                out_dev[base + j * 2] = b[0];
                out_dev[base + j * 2 + 1] = b[1];
            }
        }
    }

    // ---- Parallel full predecoded export session (decodes ALL columns ONCE across 3 threads in ~9ms!) ----

    pub fn predecode_all(&self) -> PredecodedExport {
        let n = self.count;
        let n_targets = ATTR_VEC_LEN + self.non_alias_pers.len();
        let cas = self.dec_ca();
        let bdates = self.dec_birth_date(Some(&cas));
        let ages_b = self.dec_ages_bytes_with(Some(&cas), Some(&bdates));
        let flags = self.dec_flags();

        let cas_r = &cas;
        let ages_r = &ages_b;
        let flags_r = &flags;

        let (
            (pcols, heights, lfoot, rfoot, skills, dag_cols),
            (
                nf_raw, nr_raw, ci_all, cn_raw, cu_all, cr_all, nat_all, nat_raw,
                hgn_all, hgn_raw, sq_all, sq_raw,
                hgc_modes, hgc_ids, hgc_ext_u, hgc_fb_idx, hgc_fb_raw,
                rci_has, rci_t_idxs, rci_t_raw,
            ),
            (
                uids, diffs, vals_all, wwk_all, cends_all, caps_all, apps_all, goals_all, assists_all,
                pcs_all, rc, rh, rw, rb, pas_all, lp_all, rcn_all, avgr_all,
                dp_all, gdp_all, pca_all, roles_raw,
                bip_r, bip_s, boop_r, boop_s, pip_r, pip_s, poop_r, poop_s,
            ),
        ) = std::thread::scope(|s| {
            // Thread 1: POS(14) + heights + feet + skills + 62-col DAG (~8ms)
            let h_dag = s.spawn(move || {
                let pcols = self.dec_all_pos();
                let heights = self.dec_heights(Some(&pcols));
                let (lfoot, rfoot) = self.dec_feet();
                let skills = self.dec_skills_all(Some(flags_r), Some(cas_r), Some(&pcols));
                let mask = vec![true; n_targets];
                let dag_opt = self.dec_dag_targets(
                    &mask, Some(cas_r), Some(ages_r), Some(&heights), Some((&lfoot, &rfoot)), Some(&pcols),
                );
                let dag_cols: Vec<Vec<u8>> = dag_opt.into_iter().map(|o| o.unwrap_or_else(|| vec![0u8; n])).collect();
                (pcols, heights, lfoot, rfoot, skills, dag_cols)
            });

            // Thread 2: Text/name/dict columns + hgc + rci (~2.5ms)
            let h_txt = s.spawn(move || {
                let nf_raw = self.dec_name_first();
                let nr_raw = self.dec_name_rest();
                let ci_all = self.dec_club_idxs();
                let cn_raw = self.dec_dict("club_names");
                let cu_all = self.dec_club_uids();
                let cr_all = self.dec_club_reps();
                let nat_all = self.dec_nation_idxs();
                let nat_raw = self.dec_dict("nation_ids");
                let hgn_all = unpack_idx_arr(&cm::decompress_optimal(self.col("hg_nation_ids")), n);
                let hgn_raw = self.dec_dict("hg_nation_ids");
                let sq_all = unpack_idx_arr(&cm::decompress_optimal(self.col("squad_status")), n);
                let sq_raw = self.dec_dict("squad_status");
                let (hgc_modes, hgc_ids, hgc_ext_u, hgc_fb_idx, hgc_fb_raw) = if self.hgc_bin {
                    let modes = cm::decompress_optimal(self.col("hgc_modes"));
                    let hids = self.dec_hgc_ids();
                    let ext_u = if self.hgc_ext_n > 0 {
                        unpack_delta_varint(&cm::decompress_optimal(self.col("hgc_ext_uids")), self.hgc_ext_n as usize)
                    } else { Vec::new() };
                    (modes, hids, ext_u, Vec::new(), Vec::new())
                } else {
                    let hi = unpack_idx_arr(&cm::decompress_optimal(self.col("hg_club_uids")), n);
                    let hr = self.dec_dict("hg_club_uids");
                    (Vec::new(), Vec::new(), Vec::new(), hi, hr)
                };
                let (rci_has, rci_t_idxs, rci_t_raw) = if self.rci_n > 0 {
                    (
                        cm::decompress_optimal(self.col("rci_has")),
                        unpack_idx_arr(&cm::decompress_optimal(self.col("rc_info")), self.rci_n as usize),
                        self.dec_dict("rc_info"),
                    )
                } else {
                    (Vec::new(), Vec::new(), Vec::new())
                };
                (
                    nf_raw, nr_raw, ci_all, cn_raw, cu_all, cr_all, nat_all, nat_raw,
                    hgn_all, hgn_raw, sq_all, sq_raw,
                    hgc_modes, hgc_ids, hgc_ext_u, hgc_fb_idx, hgc_fb_raw,
                    rci_has, rci_t_idxs, rci_t_raw,
                )
            });

            // Main thread (Thread 3): Numeric, financial, reps, stats, derived (~2.5ms)
            let uids = self.dec_uids();
            let diffs = self.dec_save_uid_diffs();
            let vals_all = self.dec_value_num(Some(cas_r));
            let wwk_all = self.dec_wage_wk_num(Some(cas_r), Some(flags_r));
            let cends_all = self.dec_u16("contract_end");
            let caps_all = self.dec_u16("caps");
            let apps_all = self.dec_u16("apps");
            let goals_all = self.dec_goals_or_assists("goals", Some(&apps_all));
            let assists_all = self.dec_goals_or_assists("assists", Some(&apps_all));
            let pcs_all = self.dec_i16("pc_raw");
            let (rc, rc_q) = self.dec_rep_current(Some(cas_r), Some(ages_r));
            let rh = self.dec_rep_home(Some(&rc_q));
            let rw = self.dec_rep_world(Some(&rc_q));
            let rb = self.dec_rep_bucket(Some(cas_r));
            let pas_all = self.dec_pa(Some(cas_r), Some(ages_r));
            let lp_all = self.dec_loan_parent(Some(flags_r));
            let rcn_all = self.dec_rc_num(Some(flags_r));
            let avgr_all = self.dec_avg_rating(Some(flags_r));

            let dp_all = self.dec_derived_i16("dev_pct");
            let gdp_all = self.dec_derived_i16("ga_dev_pct");
            let pca_all = self.dec_derived_i16("proj_ca");
            let roles_raw = if !self.derived_roles_nul.is_empty() {
                cm::decompress_optimal(&self.derived_roles_nul)
            } else { Vec::new() };
            let dec_role_idx = |k: &str| -> Vec<u32> {
                match self.derived_cols.get(k) {
                    Some(b) if !b.is_empty() => unpack_idx_arr(&cm::decompress_optimal(b), n),
                    _ => Vec::new(),
                }
            };
            let bip_r = dec_role_idx("best_ip_role");
            let bip_s = self.dec_derived_i16("best_ip_score");
            let boop_r = dec_role_idx("best_oop_role");
            let boop_s = self.dec_derived_i16("best_oop_score");
            let pip_r = dec_role_idx("pure_ip_role");
            let pip_s = self.dec_derived_i16("pure_ip_score");
            let poop_r = dec_role_idx("pure_oop_role");
            let poop_s = self.dec_derived_i16("pure_oop_score");

            (
                h_dag.join().unwrap(),
                h_txt.join().unwrap(),
                (
                    uids, diffs, vals_all, wwk_all, cends_all, caps_all, apps_all, goals_all, assists_all,
                    pcs_all, rc, rh, rw, rb, pas_all, lp_all, rcn_all, avgr_all,
                    dp_all, gdp_all, pca_all, roles_raw,
                    bip_r, bip_s, boop_r, boop_s, pip_r, pip_s, poop_r, poop_s,
                ),
            )
        });

        PredecodedExport {
            uids, diffs, nf_raw, nr_raw, bdates, ci_all, cn_raw, cu_all, cr_all,
            nat_all, nat_raw, hgn_all, hgn_raw, vals_all, wwk_all, cends_all,
            sq_all, sq_raw, caps_all, apps_all, goals_all, assists_all, pcs_all,
            dp_all, gdp_all, pca_all, roles_raw,
            bip_r, bip_s, boop_r, boop_s, pip_r, pip_s, poop_r, poop_s,
            cas, ages_b, heights, lfoot, rfoot, pcols, flags, rc, rh, rw, rb,
            pas_all, lp_all, rcn_all, avgr_all, skills, dag_cols,
            hgc_modes, hgc_ids, hgc_ext_u, hgc_fb_idx, hgc_fb_raw,
            rci_has, rci_t_idxs, rci_t_raw,
        }
    }

    // ---- Wire serialization (FMCS07) ----

    pub fn to_wire(&self) -> Vec<u8> {
        let mut out = Vec::with_capacity(self.core_memory_bytes() as usize + 4096);
        out.extend_from_slice(WIRE_MAGIC);
        out.extend_from_slice(&(self.count as u32).to_le_bytes());
        out.extend_from_slice(&(self.club_count as u32).to_le_bytes());
        out.extend_from_slice(&(self.meta_json.len() as u32).to_le_bytes());
        out.extend_from_slice(&self.meta_json);

        let mut bitflags: u8 = 0;
        if self.age_derived { bitflags |= 1 << 0; }
        if self.use_rans { bitflags |= 1 << 1; }
        if self.hgc_bin { bitflags |= 1 << 2; }
        if self.lp_sparse { bitflags |= 1 << 3; }
        if self.ga_sparse { bitflags |= 1 << 4; }
        if self.game_ymd.is_some() { bitflags |= 1 << 5; }
        out.push(bitflags);
        out.push(self.min_pos_rating);
        let (gy, gm, gd) = self.game_ymd.unwrap_or((0, 0, 0));
        out.extend_from_slice(&gy.to_le_bytes());
        out.push(gm);
        out.push(gd);

        for &pa in &self.pers_aliases {
            out.push(pa as u8);
        }
        out.push(self.non_alias_pers.len() as u8);
        out.extend_from_slice(&self.non_alias_pers);
        out.push(self.dag_order.len() as u8);
        out.extend_from_slice(&self.dag_order);

        out.extend_from_slice(&self.hgc_ext_n.to_le_bytes());
        out.extend_from_slice(&self.hgc_ids_n.to_le_bytes());
        out.extend_from_slice(&self.nat_exc_n.to_le_bytes());
        out.extend_from_slice(&self.rc_sparse_n.to_le_bytes());
        out.extend_from_slice(&self.rci_n.to_le_bytes());
        out.extend_from_slice(&self.lp_sparse_n.to_le_bytes());
        out.extend_from_slice(&self.avgr_sparse_n.to_le_bytes());
        out.extend_from_slice(&self.ga_sparse_n.to_le_bytes());
        for &w in &self.w_rc {
            out.extend_from_slice(&w.to_le_bytes());
        }

        // Write cols sorted by name
        let mut col_keys: Vec<&String> = self.cols.keys().collect();
        col_keys.sort();
        out.extend_from_slice(&(col_keys.len() as u32).to_le_bytes());
        for k in col_keys {
            let kb = k.as_bytes();
            let vb = &self.cols[k];
            out.extend_from_slice(&(kb.len() as u16).to_le_bytes());
            out.extend_from_slice(kb);
            out.extend_from_slice(&(vb.len() as u32).to_le_bytes());
            out.extend_from_slice(vb);
        }

        // Write dicts sorted by name
        let mut dict_keys: Vec<&String> = self.dicts.keys().collect();
        dict_keys.sort();
        out.extend_from_slice(&(dict_keys.len() as u32).to_le_bytes());
        for k in dict_keys {
            let kb = k.as_bytes();
            let vb = &self.dicts[k];
            out.extend_from_slice(&(kb.len() as u16).to_le_bytes());
            out.extend_from_slice(kb);
            out.extend_from_slice(&(vb.len() as u32).to_le_bytes());
            out.extend_from_slice(vb);
        }

        // FMCS09 trailing CompactStatsBlock (0u32 if absent)
        if let Some(ref sb) = self.stats_block {
            let sb_b = sb.to_bytes();
            out.extend_from_slice(&(sb_b.len() as u32).to_le_bytes());
            out.extend_from_slice(&sb_b);
        } else {
            out.extend_from_slice(&0u32.to_le_bytes());
        }

        // Optional FMCS09 trailing compressed clubs_meta & club_colors blobs (omitted when both absent)
        let cm_opt = self.clubs_meta.lock().ok().and_then(|g| g.clone()).filter(|v| !v.is_empty());
        let cc_opt = self.club_colors.lock().ok().and_then(|g| g.clone()).filter(|v| !v.is_empty());
        if cm_opt.is_some() || cc_opt.is_some() {
            if let Some(ref cm_b) = cm_opt {
                out.extend_from_slice(&(cm_b.len() as u32).to_le_bytes());
                out.extend_from_slice(cm_b);
            } else {
                out.extend_from_slice(&0u32.to_le_bytes());
            }
            if let Some(ref cc_b) = cc_opt {
                out.extend_from_slice(&(cc_b.len() as u32).to_le_bytes());
                out.extend_from_slice(cc_b);
            }
        }
        out
    }

    pub fn from_wire(data: &[u8]) -> Result<Self, &'static str> {
        let is_v9 = data.len() >= 18 && &data[..6] == WIRE_MAGIC;
        let is_v8 = data.len() >= 18 && &data[..6] == WIRE_MAGIC_V8;
        if !is_v9 && !is_v8 {
            return Err("Invalid FMCS09/FMCS08 magic");
        }
        let mut off = 6usize;
        fn rslice<'a>(d: &'a [u8], o: &mut usize, n: usize) -> Result<&'a [u8], &'static str> {
            let end = o.checked_add(n).ok_or("wire offset overflow")?;
            if end > d.len() {
                return Err("truncated wire data");
            }
            let sl = &d[*o..end];
            *o = end;
            Ok(sl)
        }
        let ru8 = |d: &[u8], o: &mut usize| -> Result<u8, &'static str> {
            Ok(rslice(d, o, 1)?[0])
        };
        let ru16 = |d: &[u8], o: &mut usize| -> Result<u16, &'static str> {
            let s = rslice(d, o, 2)?;
            Ok(u16::from_le_bytes([s[0], s[1]]))
        };
        let ri16 = |d: &[u8], o: &mut usize| -> Result<i16, &'static str> {
            let s = rslice(d, o, 2)?;
            Ok(i16::from_le_bytes([s[0], s[1]]))
        };
        let ru32 = |d: &[u8], o: &mut usize| -> Result<u32, &'static str> {
            let s = rslice(d, o, 4)?;
            Ok(u32::from_le_bytes([s[0], s[1], s[2], s[3]]))
        };
        let ri32 = |d: &[u8], o: &mut usize| -> Result<i32, &'static str> {
            let s = rslice(d, o, 4)?;
            Ok(i32::from_le_bytes([s[0], s[1], s[2], s[3]]))
        };

        let count = ru32(data, &mut off)? as usize;
        let club_count = ru32(data, &mut off)? as usize;
        let meta_len = ru32(data, &mut off)? as usize;
        let meta_json = rslice(data, &mut off, meta_len)?.to_vec();

        let bitflags = ru8(data, &mut off)?;
        let min_pos_rating = ru8(data, &mut off)?.clamp(1, 20);
        let gy = ri32(data, &mut off)?;
        let gm = ru8(data, &mut off)?;
        let gd = ru8(data, &mut off)?;
        let game_ymd = if (bitflags & (1 << 5)) != 0 { Some((gy, gm, gd)) } else { None };

        let mut pers_aliases = [-1i8; N_PERS];
        let pa_sl = rslice(data, &mut off, N_PERS)?;
        for i in 0..N_PERS {
            pers_aliases[i] = pa_sl[i] as i8;
        }
        let nap_len = ru8(data, &mut off)? as usize;
        let non_alias_pers = rslice(data, &mut off, nap_len)?.to_vec();
        let do_len = ru8(data, &mut off)? as usize;
        let dag_order = rslice(data, &mut off, do_len)?.to_vec();

        let hgc_ext_n = ru32(data, &mut off)?;
        let hgc_ids_n = ru32(data, &mut off)?;
        let nat_exc_n = ru32(data, &mut off)?;
        let rc_sparse_n = ru32(data, &mut off)?;
        let rci_n = ru32(data, &mut off)?;
        let lp_sparse_n = ru32(data, &mut off)?;
        let avgr_sparse_n = ru32(data, &mut off)?;
        let ga_sparse_n = ru32(data, &mut off)?;
        let mut w_rc = [0i16; 4];
        for i in 0..4 {
            w_rc[i] = ri16(data, &mut off)?;
        }

        let n_cols = ru32(data, &mut off)? as usize;
        if n_cols > 4096 {
            return Err("excessive wire col count");
        }
        let mut cols = HashMap::with_capacity(n_cols);
        for _ in 0..n_cols {
            let kl = ru16(data, &mut off)? as usize;
            let k = std::str::from_utf8(rslice(data, &mut off, kl)?).unwrap_or("").to_string();
            let vl = ru32(data, &mut off)? as usize;
            let v = rslice(data, &mut off, vl)?.to_vec();
            cols.insert(k, v);
        }

        let n_dicts = ru32(data, &mut off)? as usize;
        if n_dicts > 1024 {
            return Err("excessive wire dict count");
        }
        let mut dicts = HashMap::with_capacity(n_dicts);
        for _ in 0..n_dicts {
            let kl = ru16(data, &mut off)? as usize;
            let k = std::str::from_utf8(rslice(data, &mut off, kl)?).unwrap_or("").to_string();
            let vl = ru32(data, &mut off)? as usize;
            let v = rslice(data, &mut off, vl)?.to_vec();
            dicts.insert(k, v);
        }

        let stats_block = if is_v9 && off < data.len() {
            let sbl = ru32(data, &mut off)? as usize;
            let sb_slice = rslice(data, &mut off, sbl)?;
            if sbl > 0 {
                let sb = CompactStatsBlock::from_bytes(sb_slice)?;
                if sb.active_count > count {
                    return Err("stats block active_count exceeds player count");
                }
                Some(sb)
            } else {
                None
            }
        } else {
            None
        };

        let clubs_meta_blob = if is_v9 && off < data.len() {
            let cml = ru32(data, &mut off)? as usize;
            let cm_slice = rslice(data, &mut off, cml)?;
            if cml > 0 {
                Some(cm_slice.to_vec())
            } else {
                None
            }
        } else {
            None
        };

        let club_colors_blob = if is_v9 && off < data.len() {
            let ccl = ru32(data, &mut off)? as usize;
            let cc_slice = rslice(data, &mut off, ccl)?;
            if ccl > 0 {
                Some(cc_slice.to_vec())
            } else {
                None
            }
        } else {
            None
        };

        // Validate wire invariants so corrupt headers can never panic downstream decoders
        let mut seen_nap = [false; N_PERS];
        for &p in &non_alias_pers {
            let pu = p as usize;
            if pu >= N_PERS || seen_nap[pu] {
                return Err("invalid non_alias_pers");
            }
            seen_nap[pu] = true;
        }
        for pi in 0..N_PERS {
            let ai = pers_aliases[pi];
            if ai >= 0 {
                if (ai as usize) >= ATTR_VEC_LEN {
                    return Err("invalid pers_alias index");
                }
            } else if !seen_nap[pi] {
                return Err("missing non_alias_pers entry");
            }
        }
        let n_targets = ATTR_VEC_LEN + non_alias_pers.len();
        for &ti in &dag_order {
            if (ti as usize) >= n_targets {
                return Err("invalid dag_order target");
            }
        }

        Ok(Self {
            count,
            club_count,
            meta_json,
            age_derived: (bitflags & (1 << 0)) != 0,
            use_rans: (bitflags & (1 << 1)) != 0,
            hgc_bin: (bitflags & (1 << 2)) != 0,
            lp_sparse: (bitflags & (1 << 3)) != 0,
            ga_sparse: (bitflags & (1 << 4)) != 0,
            game_ymd,
            min_pos_rating,
            pers_aliases,
            non_alias_pers,
            dag_order,
            hgc_ext_n,
            hgc_ids_n,
            nat_exc_n,
            rc_sparse_n,
            rci_n,
            lp_sparse_n,
            avgr_sparse_n,
            ga_sparse_n,
            w_rc,
            cols,
            dicts,
            derived_cols: HashMap::new(),
            derived_roles_nul: Vec::new(),
            derived_sigs: HashMap::new(),
            stats_block,
            stats_cache: Mutex::new((0, None)),
            clubs_meta: Mutex::new(clubs_meta_blob),
            club_colors: Mutex::new(club_colors_blob),
            clubs_cache: Mutex::new((0, None)),
        })
    }

    // ---- Builder from packed raw column bundle (runs in parallel Rust threads!) ----

    pub fn build_from_packed(buf: &[u8]) -> Result<Self, &'static str> {
        let mut off = 0usize;
        fn read_u32(b: &[u8], o: &mut usize) -> Result<u32, &'static str> {
            let end = o.checked_add(4).ok_or("Packed offset overflow")?;
            if end > b.len() { return Err("Packed input truncated"); }
            let v = u32::from_le_bytes([b[*o], b[*o + 1], b[*o + 2], b[*o + 3]]);
            *o = end;
            Ok(v)
        }
        fn read_slice<'a>(b: &'a [u8], o: &mut usize) -> Result<&'a [u8], &'static str> {
            let l = read_u32(b, o)? as usize;
            let end = o.checked_add(l).ok_or("Packed slice overflow")?;
            if end > b.len() { return Err("Packed slice truncated"); }
            let s = &b[*o..end];
            *o = end;
            Ok(s)
        }
        if buf.len() < 24 { return Err("Packed input too short"); }
        let n = read_u32(buf, &mut off)? as usize;
        let n_clubs = read_u32(buf, &mut off)? as usize;
        let age_derived = buf[off] != 0; off += 1;
        let has_ymd = buf[off] != 0; off += 1;
        let gy = i32::from_le_bytes(buf[off..off + 4].try_into().unwrap()); off += 4;
        let gm = buf[off]; off += 1;
        let gd = buf[off]; off += 1;
        let game_ymd = if has_ymd { Some((gy, gm, gd)) } else { None };
        let fast_a = [buf[off] as usize, buf[off + 1] as usize, buf[off + 2] as usize, buf[off + 3] as usize];
        off += 4;

        let meta_json = read_slice(buf, &mut off)?.to_vec();

        // Typed arrays (already in original input order; Rust will sort clubs by club_uid & rows by uid!)
        let uids_b = read_slice(buf, &mut off)?;
        let suid_diffs_b = read_slice(buf, &mut off)?;
        let names_nul = read_slice(buf, &mut off)?;
        let ages_raw = read_slice(buf, &mut off)?;
        let bdates_b = read_slice(buf, &mut off)?;
        let club_idxs_b = read_slice(buf, &mut off)?;
        let club_names_nul = read_slice(buf, &mut off)?;
        let club_uids_b = read_slice(buf, &mut off)?;
        let club_reps_b = read_slice(buf, &mut off)?;
        let flags_raw = read_slice(buf, &mut off)?;
        let nat_nul_raw = read_slice(buf, &mut off)?;
        let hgn_nul_raw = read_slice(buf, &mut off)?;
        let hgc_nul_raw = read_slice(buf, &mut off)?;
        let heights_b = read_slice(buf, &mut off)?;
        let lfoot_raw = read_slice(buf, &mut off)?;
        let rfoot_raw = read_slice(buf, &mut off)?;
        let lp_b = read_slice(buf, &mut off)?;
        let val_b = read_slice(buf, &mut off)?;
        let rcn_b = read_slice(buf, &mut off)?;
        let rci_nul_raw = read_slice(buf, &mut off)?;
        let wwk_b = read_slice(buf, &mut off)?;
        let cends_b = read_slice(buf, &mut off)?;
        let sq_nul_raw = read_slice(buf, &mut off)?;
        let caps_b = read_slice(buf, &mut off)?;
        let apps_b = read_slice(buf, &mut off)?;
        let goals_b = read_slice(buf, &mut off)?;
        let assists_b = read_slice(buf, &mut off)?;
        let avgr_b = read_slice(buf, &mut off)?;
        let cas_b = read_slice(buf, &mut off)?;
        let pa_diffs_b = read_slice(buf, &mut off)?;
        let pc_raws_b = read_slice(buf, &mut off)?;
        let pers_all_b = read_slice(buf, &mut off)?;   // 16 * n (col-major)
        let rc_b = read_slice(buf, &mut off)?;
        let rh_b = read_slice(buf, &mut off)?;
        let rw_b = read_slice(buf, &mut off)?;
        let rb_raw = read_slice(buf, &mut off)?;
        let attrs_all_b = read_slice(buf, &mut off)?;  // 54 * n (col-major)
        let pos_all_b = read_slice(buf, &mut off)?;    // 14 * n (col-major)
        let skills_raw_packed = read_slice(buf, &mut off)?; // per row: len u8 + bytes (if FLAG_SKILLS_NONE, len=0)

        let need_n = |mul: usize| -> Result<usize, &'static str> {
            n.checked_mul(mul).ok_or("Packed n overflow")
        };
        let need_c = |mul: usize| -> Result<usize, &'static str> {
            n_clubs.checked_mul(mul).ok_or("Packed n_clubs overflow")
        };
        if uids_b.len() < need_n(8)?
            || suid_diffs_b.len() < need_n(8)?
            || ages_raw.len() < n
            || bdates_b.len() < need_n(2)?
            || club_idxs_b.len() < need_n(4)?
            || club_uids_b.len() < need_c(8)?
            || club_reps_b.len() < need_c(4)?
            || flags_raw.len() < n
            || heights_b.len() < need_n(2)?
            || lfoot_raw.len() < n
            || rfoot_raw.len() < n
            || lp_b.len() < need_n(8)?
            || val_b.len() < need_n(8)?
            || rcn_b.len() < need_n(8)?
            || wwk_b.len() < need_n(8)?
            || cends_b.len() < need_n(2)?
            || caps_b.len() < need_n(2)?
            || apps_b.len() < need_n(2)?
            || goals_b.len() < need_n(2)?
            || assists_b.len() < need_n(2)?
            || avgr_b.len() < need_n(2)?
            || cas_b.len() < need_n(2)?
            || pa_diffs_b.len() < need_n(2)?
            || pc_raws_b.len() < need_n(2)?
            || pers_all_b.len() < need_n(N_PERS)?
            || rc_b.len() < need_n(4)?
            || rh_b.len() < need_n(4)?
            || rw_b.len() < need_n(4)?
            || rb_raw.len() < n
            || attrs_all_b.len() < need_n(ATTR_VEC_LEN)?
            || pos_all_b.len() < need_n(14)?
        {
            return Err("Packed column slice length mismatch");
        }

        let to_i64 = |b: &[u8], len: usize| -> Vec<i64> {
            (0..len).map(|i| i64::from_le_bytes(b[i * 8..i * 8 + 8].try_into().unwrap())).collect()
        };
        let to_i32 = |b: &[u8], len: usize| -> Vec<i32> {
            (0..len).map(|i| i32::from_le_bytes(b[i * 4..i * 4 + 4].try_into().unwrap())).collect()
        };
        let to_u32 = |b: &[u8], len: usize| -> Vec<u32> {
            (0..len).map(|i| u32::from_le_bytes(b[i * 4..i * 4 + 4].try_into().unwrap())).collect()
        };
        let to_u16 = |b: &[u8], len: usize| -> Vec<u16> {
            (0..len).map(|i| u16::from_le_bytes(b[i * 2..i * 2 + 2].try_into().unwrap())).collect()
        };
        let to_i16 = |b: &[u8], len: usize| -> Vec<i16> {
            (0..len).map(|i| i16::from_le_bytes(b[i * 2..i * 2 + 2].try_into().unwrap())).collect()
        };

        let uids_raw = to_i64(uids_b, n);
        let suid_diffs_raw = to_i64(suid_diffs_b, n);
        let bdates_raw = to_u16(bdates_b, n);
        let club_idxs_raw = to_u32(club_idxs_b, n);
        if n_clubs > 0 && club_idxs_raw.iter().any(|&c| (c as usize) >= n_clubs) {
            return Err("Packed club index out of range");
        }
        let club_uids_raw = to_i64(club_uids_b, n_clubs);
        let club_reps_raw = to_i32(club_reps_b, n_clubs);
        let club_names_raw: Vec<&[u8]> = if n_clubs == 0 { Vec::new() } else { split_nul(club_names_nul) };
        if club_names_raw.len() < n_clubs {
            return Err("Packed club_names count mismatch");
        }

        let names_raw: Vec<&[u8]> = if n == 0 { Vec::new() } else { split_nul(names_nul) };
        let nat_raw: Vec<&[u8]> = if n == 0 { Vec::new() } else { split_nul(nat_nul_raw) };
        let hgn_raw: Vec<&[u8]> = if n == 0 { Vec::new() } else { split_nul(hgn_nul_raw) };
        let hgc_raw: Vec<&[u8]> = if n == 0 { Vec::new() } else { split_nul(hgc_nul_raw) };
        let rci_raw: Vec<&[u8]> = if n == 0 { Vec::new() } else { split_nul(rci_nul_raw) };
        let sq_raw: Vec<&[u8]> = if n == 0 { Vec::new() } else { split_nul(sq_nul_raw) };
        if names_raw.len() < n || nat_raw.len() < n || hgn_raw.len() < n || hgc_raw.len() < n || rci_raw.len() < n || sq_raw.len() < n {
            return Err("Packed string column count mismatch");
        }

        let heights_raw = to_u16(heights_b, n);
        let lp_raw = to_i64(lp_b, n);
        let val_raw = to_i64(val_b, n);
        let rcn_raw = to_i64(rcn_b, n);
        let wwk_raw = to_i64(wwk_b, n);
        let cends_raw = to_u16(cends_b, n);
        let caps_raw = to_u16(caps_b, n);
        let apps_raw = to_u16(apps_b, n);
        let goals_raw = to_u16(goals_b, n);
        let assists_raw = to_u16(assists_b, n);
        let avgr_raw = to_i16(avgr_b, n);
        let cas_raw = to_u16(cas_b, n);
        let pa_diffs_raw = to_i16(pa_diffs_b, n);
        let pc_raws_raw = to_i16(pc_raws_b, n);
        let rc_raw = to_i32(rc_b, n);
        let rh_raw = to_i32(rh_b, n);
        let rw_raw = to_i32(rw_b, n);

        // Parse skills slices per raw row
        let mut skills_slices_raw: Vec<Option<&[u8]>> = Vec::with_capacity(n);
        let mut sk_off = 0usize;
        for i in 0..n {
            if sk_off >= skills_raw_packed.len() {
                return Err("Packed skills truncated");
            }
            let slen = skills_raw_packed[sk_off] as usize;
            sk_off += 1;
            if (flags_raw[i] & FLAG_SKILLS_NONE) != 0 {
                skills_slices_raw.push(None);
            } else {
                if sk_off + slen > skills_raw_packed.len() {
                    return Err("Packed skill payload truncated");
                }
                skills_slices_raw.push(Some(&skills_raw_packed[sk_off..sk_off + slen]));
                sk_off += slen;
            }
        }

        // 1. Sort clubs ascending by (club_uid, club_name)
        let mut c_order: Vec<usize> = (0..n_clubs).collect();
        c_order.sort_by(|&a, &b| club_uids_raw[a].cmp(&club_uids_raw[b]).then_with(|| club_names_raw[a].cmp(club_names_raw[b])));
        let mut old_to_new_c = vec![0u32; n_clubs];
        let mut club_uids = Vec::with_capacity(n_clubs);
        let mut club_reps = Vec::with_capacity(n_clubs);
        let mut club_names_sorted: Vec<&[u8]> = Vec::with_capacity(n_clubs);
        for (new_ci, &old_ci) in c_order.iter().enumerate() {
            old_to_new_c[old_ci] = new_ci as u32;
            club_uids.push(club_uids_raw[old_ci]);
            club_reps.push(club_reps_raw[old_ci]);
            club_names_sorted.push(club_names_raw[old_ci]);
        }
        let mut club_names_joined = Vec::new();
        for (i, cn) in club_names_sorted.iter().enumerate() {
            if i > 0 { club_names_joined.push(0); }
            club_names_joined.extend_from_slice(cn);
        }

        // 2. Sort player rows ascending by uid (stable)
        let mut order: Vec<usize> = (0..n).collect();
        order.sort_by_key(|&i| uids_raw[i]);

        let uids: Vec<i64> = order.iter().map(|&i| uids_raw[i]).collect();
        let suid_diffs: Vec<i64> = order.iter().map(|&i| suid_diffs_raw[i]).collect();
        let bdates: Vec<u16> = order.iter().map(|&i| bdates_raw[i]).collect();
        let ages_b: Vec<u8> = order.iter().map(|&i| ages_raw[i]).collect();
        let club_idxs: Vec<u32> = order.iter().map(|&i| if n_clubs > 0 { old_to_new_c[club_idxs_raw[i] as usize] } else { 0 }).collect();
        let flags: Vec<u8> = order.iter().map(|&i| flags_raw[i]).collect();
        let heights: Vec<u16> = order.iter().map(|&i| heights_raw[i]).collect();
        let lfoot: Vec<u8> = order.iter().map(|&i| lfoot_raw[i]).collect();
        let rfoot: Vec<u8> = order.iter().map(|&i| rfoot_raw[i]).collect();
        let loan_parents: Vec<i64> = order.iter().map(|&i| lp_raw[i]).collect();
        let values: Vec<i64> = order.iter().map(|&i| val_raw[i]).collect();
        let rc_nums: Vec<i64> = order.iter().map(|&i| rcn_raw[i]).collect();
        let wages_wk: Vec<i64> = order.iter().map(|&i| wwk_raw[i]).collect();
        let cends: Vec<u16> = order.iter().map(|&i| cends_raw[i]).collect();
        let caps: Vec<u16> = order.iter().map(|&i| caps_raw[i]).collect();
        let apps: Vec<u16> = order.iter().map(|&i| apps_raw[i]).collect();
        let goals: Vec<u16> = order.iter().map(|&i| goals_raw[i]).collect();
        let assists: Vec<u16> = order.iter().map(|&i| assists_raw[i]).collect();
        let avg_ratings: Vec<i16> = order.iter().map(|&i| avgr_raw[i]).collect();
        let cas: Vec<u16> = order.iter().map(|&i| cas_raw[i]).collect();
        let pa_diffs: Vec<i16> = order.iter().map(|&i| pa_diffs_raw[i]).collect();
        let pc_raws: Vec<i16> = order.iter().map(|&i| pc_raws_raw[i]).collect();
        let rep_curr: Vec<i32> = order.iter().map(|&i| rc_raw[i]).collect();
        let rep_home: Vec<i32> = order.iter().map(|&i| rh_raw[i]).collect();
        let rep_world: Vec<i32> = order.iter().map(|&i| rw_raw[i]).collect();
        let rep_bucket: Vec<u8> = order.iter().map(|&i| rb_raw[i]).collect();

        // Split player names into first + rest slices (exact lossless: first + rest == original!)
        let mut name_first_slices: Vec<&[u8]> = Vec::with_capacity(n);
        let mut name_rest_slices: Vec<&[u8]> = Vec::with_capacity(n);
        for &orig_i in &order {
            let nm = names_raw[orig_i];
            if let Some(sp) = nm.iter().position(|&b| b == b' ') {
                name_first_slices.push(&nm[..sp]);
                name_rest_slices.push(&nm[sp..]);
            } else {
                name_first_slices.push(nm);
                name_rest_slices.push(b"");
            }
        }

        // Club reps // 50 + sparse exceptions
        let mut crep_q = vec![255u8; n_clubs];
        let mut crep_exc: Vec<(u32, i32)> = Vec::new();
        for ci in 0..n_clubs {
            let rv = club_reps[ci];
            if rv == INT32_NONE {
                crep_q[ci] = 255;
            } else if (0..=12700).contains(&rv) && (rv % 50) == 0 {
                crep_q[ci] = (rv / 50) as u8;
            } else {
                crep_q[ci] = (rv / 50).clamp(0, 254) as u8;
                crep_exc.push((ci as u32, rv));
            }
        }

        // Nation IDs + club_dom_nat prediction
        let nat_ord: Vec<&[u8]> = order.iter().map(|&i| nat_raw[i]).collect();
        let mut nat_map: HashMap<&[u8], u32> = HashMap::new();
        let mut nat_keys: Vec<&[u8]> = Vec::new();
        let mut nat_ids_arr = Vec::with_capacity(n);
        for &s in &nat_ord {
            let id = match nat_map.get(s) {
                Some(&id) => id,
                None => {
                    let id = nat_keys.len() as u32;
                    nat_map.insert(s, id);
                    nat_keys.push(s);
                    id
                }
            };
            nat_ids_arr.push(id);
        }
        let n_nat_dict = nat_keys.len().max(1);
        let mut nat_nul = Vec::new();
        for (i, k) in nat_keys.iter().enumerate() {
            if i > 0 { nat_nul.push(0); }
            nat_nul.extend_from_slice(k);
        }
        let mut club_nat_cnt: Vec<HashMap<u32, u32>> = vec![HashMap::new(); n_clubs];
        for i in 0..n {
            if n_clubs > 0 {
                *club_nat_cnt[club_idxs[i] as usize].entry(nat_ids_arr[i]).or_insert(0) += 1;
            }
        }
        let club_dom_nat: Vec<u32> = (0..n_clubs)
            .map(|ci| {
                club_nat_cnt[ci]
                    .iter()
                    .max_by(|a, b| a.1.cmp(b.1).then_with(|| b.0.cmp(a.0)))
                    .map(|(&k, _)| k)
                    .unwrap_or(0)
            })
            .collect();
        let mut nat_is_dom = vec![0u8; n];
        let mut nat_exc_arr: Vec<u32> = Vec::new();
        for i in 0..n {
            let ni = nat_ids_arr[i];
            if n_clubs > 0 && ni == club_dom_nat[club_idxs[i] as usize] {
                nat_is_dom[i] = 1;
            } else {
                nat_exc_arr.push(ni);
            }
        }
        let nat_exc_n = nat_exc_arr.len() as u32;

        // hg_nation_ids relative ('=' primary nation)
        let mut hgn_rel: Vec<&[u8]> = Vec::with_capacity(n);
        for (pos_i, &orig_i) in order.iter().enumerate() {
            let s = hgn_raw[orig_i];
            if s.is_empty() {
                hgn_rel.push(b"");
            } else {
                let ns = nat_ord[pos_i];
                let prim = match ns.iter().position(|&b| b == b',') {
                    Some(p) => &ns[..p],
                    None => ns,
                };
                if !prim.is_empty() && prim != b"=" && s == prim {
                    hgn_rel.push(b"=");
                } else {
                    hgn_rel.push(s);
                }
            }
        }
        let (hgn_idx_b, hgn_nul) = intern_bytes(&hgn_rel);

        // hg_club_uids binary club-index encoding
        let mut cuid_to_cidx: HashMap<i64, u32> = HashMap::with_capacity(n_clubs);
        for ci in 0..n_clubs {
            let cu = club_uids[ci];
            if cu != INT64_NONE {
                cuid_to_cidx.entry(cu).or_insert(ci as u32);
            }
        }
        let hgc_ord: Vec<&[u8]> = order.iter().map(|&i| hgc_raw[i]).collect();
        let mut hgc_bin = true;
        let mut ext_uid_set: Vec<i64> = Vec::new();
        for &s in &hgc_ord {
            if s.is_empty() { continue; }
            let mut cnt = 0usize;
            for tok in s.split(|&b| b == b',') {
                cnt += 1;
                if cnt > 250 { hgc_bin = false; break; }
                if tok == b"None" { continue; }
                if let Ok(ts) = std::str::from_utf8(tok) {
                    if let Ok(u) = ts.parse::<i64>() {
                        if u < 0 {
                            hgc_bin = false;
                            break;
                        }
                        if !cuid_to_cidx.contains_key(&u) {
                            ext_uid_set.push(u);
                        }
                    } else { hgc_bin = false; break; }
                } else { hgc_bin = false; break; }
            }
            if !hgc_bin { break; }
        }
        let mut raw_cols: Vec<(String, Vec<u8>)> = Vec::new();
        let mut raw_dicts: Vec<(String, Vec<u8>)> = vec![
            ("club_names".to_string(), club_names_joined),
            ("nation_ids".to_string(), nat_nul),
            ("hg_nation_ids".to_string(), hgn_nul),
        ];
        let mut cols: HashMap<String, Vec<u8>> = HashMap::new();

        let (hgc_ext_n, hgc_ids_n, hgc_ids_vec, hgc_ids_card) = if hgc_bin {
            ext_uid_set.sort_unstable();
            ext_uid_set.dedup();
            let mut ext_map: HashMap<i64, u32> = HashMap::with_capacity(ext_uid_set.len());
            for (j, &u) in ext_uid_set.iter().enumerate() {
                ext_map.insert(u, (n_clubs + j) as u32);
            }
            let none_tok = (n_clubs + ext_uid_set.len()) as u32;
            let mut hgc_modes = vec![0u8; n];
            let mut hgc_ids: Vec<u32> = Vec::new();
            for (i, &s) in hgc_ord.iter().enumerate() {
                if s.is_empty() {
                    hgc_modes[i] = 0;
                    continue;
                }
                let own_cu = if n_clubs > 0 { club_uids[club_idxs[i] as usize] } else { INT64_NONE };
                let is_own = own_cu != INT64_NONE
                    && std::str::from_utf8(s).ok().and_then(|t| t.parse::<i64>().ok()) == Some(own_cu);
                if is_own {
                    hgc_modes[i] = 1;
                } else {
                    let mut cnt = 0u8;
                    for tok in s.split(|&b| b == b',') {
                        cnt += 1;
                        if tok == b"None" {
                            hgc_ids.push(none_tok);
                        } else {
                            let u = std::str::from_utf8(tok).unwrap().parse::<i64>().unwrap();
                            let cid = cuid_to_cidx.get(&u).copied().unwrap_or_else(|| ext_map[&u]);
                            hgc_ids.push(cid);
                        }
                    }
                    hgc_modes[i] = 1 + cnt;
                }
            }
            let ext_n = ext_uid_set.len() as u32;
            let ids_n = hgc_ids.len() as u32;
            raw_cols.push(("hgc_modes".to_string(), hgc_modes));
            raw_cols.push(("hgc_ext_uids".to_string(), if ext_uid_set.is_empty() { Vec::new() } else { pack_delta_varint(&ext_uid_set) }));
            (ext_n, ids_n, hgc_ids, (none_tok + 1) as usize)
        } else {
            let (idx_b, nul_b) = intern_bytes(&hgc_ord);
            raw_cols.push(("hg_club_uids".to_string(), idx_b));
            raw_dicts.push(("hg_club_uids".to_string(), nul_b));
            (0, 0, Vec::new(), 1usize)
        };

        // Sparse rc_num + $-template deduped sparse rc_info
        let rc_sparse: Vec<i64> = (0..n).filter(|&i| (flags[i] & FLAG_RC_NONE) == 0).map(|i| rc_nums[i]).collect();
        let rc_sparse_n = rc_sparse.len() as u32;

        let mut rci_has = vec![0u8; n];
        let mut rci_tpl_owned: Vec<Vec<u8>> = Vec::new();
        for (pos_i, &orig_i) in order.iter().enumerate() {
            let s = rci_raw[orig_i];
            if !s.is_empty() {
                rci_has[pos_i] = 1;
                let mut out_s = s.to_vec();
                if (flags[pos_i] & FLAG_RC_NONE) == 0 {
                    if let Ok(st) = std::str::from_utf8(s) {
                        if !st.contains("=$") {
                            let needle = format!("={}", rc_nums[pos_i]);
                            if let Some(p) = st.find(&needle) {
                                let mut rep = String::with_capacity(st.len());
                                rep.push_str(&st[..p]);
                                rep.push_str("=$");
                                rep.push_str(&st[p + needle.len()..]);
                                out_s = rep.into_bytes();
                            }
                        }
                    }
                }
                rci_tpl_owned.push(out_s);
            }
        }
        let rci_n = rci_tpl_owned.len() as u32;
        let rci_refs: Vec<&[u8]> = rci_tpl_owned.iter().map(|v| v.as_slice()).collect();
        let (rci_idx_b, rci_nul) = intern_bytes(&rci_refs);
        raw_cols.push(("rci_has".to_string(), rci_has));
        raw_cols.push(("rc_info".to_string(), rci_idx_b));
        raw_dicts.push(("rc_info".to_string(), rci_nul));

        // Sparse loan_parent
        let lp_sparse = (0..n).all(|i| (flags[i] & FLAG_ON_LOAN) != 0 || loan_parents[i] == INT64_NONE);
        let lp_vals: Vec<i64> = if lp_sparse {
            (0..n).filter(|&i| (flags[i] & FLAG_ON_LOAN) != 0).map(|i| loan_parents[i]).collect()
        } else {
            loan_parents.clone()
        };
        let lp_sparse_n = lp_vals.len() as u32;

        // Sparse avg_rating
        let avgr_sparse: Vec<i16> = (0..n).filter(|&i| (flags[i] & FLAG_AVGR_NONE) == 0).map(|i| avg_ratings[i]).collect();
        let avgr_sparse_n = avgr_sparse.len() as u32;
        raw_cols.push(("avg_rating".to_string(), pack_i16_transposed(&avgr_sparse)));

        // Sparse goals & assists
        let ga_sparse = (0..n).all(|i| apps[i] > 0 || (goals[i] == 0 && assists[i] == 0));
        let ga_sparse_n = if ga_sparse {
            let g_sp: Vec<u16> = (0..n).filter(|&i| apps[i] > 0).map(|i| goals[i]).collect();
            let a_sp: Vec<u16> = (0..n).filter(|&i| apps[i] > 0).map(|i| assists[i]).collect();
            let gn = g_sp.len() as u32;
            raw_cols.push(("goals".to_string(), pack_u16_transposed(&g_sp)));
            raw_cols.push(("assists".to_string(), pack_u16_transposed(&a_sp)));
            gn
        } else {
            raw_cols.push(("goals".to_string(), pack_u16_transposed(&goals)));
            raw_cols.push(("assists".to_string(), pack_u16_transposed(&assists)));
            n as u32
        };

        // Squad status
        let sq_ord: Vec<&[u8]> = order.iter().map(|&i| sq_raw[i]).collect();
        let (sq_idx_b, sq_nul) = intern_bytes(&sq_ord);
        raw_cols.push(("squad_status".to_string(), sq_idx_b));
        raw_dicts.push(("squad_status".to_string(), sq_nul));

        // Sorted attrs(54), pos(14), pers(16) + 0-byte personality aliasing!
        let mut attr_sorted: Vec<Vec<u8>> = Vec::with_capacity(ATTR_VEC_LEN);
        for k in 0..ATTR_VEC_LEN {
            let src = &attrs_all_b[k * n..(k + 1) * n];
            attr_sorted.push(order.iter().map(|&i| src[i]).collect());
        }
        let mut pos_sorted: Vec<Vec<u8>> = Vec::with_capacity(14);
        for k in 0..14 {
            let src = &pos_all_b[k * n..(k + 1) * n];
            pos_sorted.push(order.iter().map(|&i| src[i]).collect());
        }
        let mut pers_aliases = [-1i8; N_PERS];
        let mut non_alias_pers: Vec<u8> = Vec::new();
        let mut non_alias_pers_cols: Vec<Vec<u8>> = Vec::new();
        for pi in 0..N_PERS {
            let src = &pers_all_b[pi * n..(pi + 1) * n];
            let p_col: Vec<u8> = order.iter().map(|&i| src[i]).collect();
            let cand = PERS_ATTR_CAND[pi];
            if cand >= 0 && p_col == attr_sorted[cand as usize] {
                pers_aliases[pi] = cand;
            } else {
                non_alias_pers.push(pi as u8);
                non_alias_pers_cols.push(p_col);
            }
        }

        // Core raw streams (club, nat_exc, hgc_ids run in parallel thread scope below!)
        raw_cols.push(("club_uids_d".to_string(), if n_clubs > 0 { pack_delta_varint(&club_uids) } else { Vec::new() }));
        raw_cols.push(("club_reps_d".to_string(), crep_q.clone()));
        raw_cols.push(("club_dom_nat".to_string(), if n_clubs > 0 { pack_idx_arr(&club_dom_nat, n_nat_dict) } else { Vec::new() }));
        raw_cols.push(("flags".to_string(), flags.clone()));
        raw_cols.push(("nat_is_dom".to_string(), nat_is_dom));
        raw_cols.push(("hg_nation_ids".to_string(), hgn_idx_b));
        raw_cols.push(("caps".to_string(), pack_u16_transposed(&caps)));
        raw_cols.push(("apps".to_string(), pack_u16_transposed(&apps)));
        raw_cols.push(("pc_raw".to_string(), pack_i16_transposed(&pc_raws)));
        if !crep_exc.is_empty() {
            cols.insert("club_reps_exc".to_string(), pack_sparse_exc(&crep_exc));
        }
        if !age_derived {
            raw_cols.push(("age".to_string(), ages_b.clone()));
        }

        // Engage contextual rANS + 8-regime OMP-12 DAG when n >= 500
        let use_rans = n >= 500;
        let mut w_rc = [0i16; 4];
        let mut dag_order: Vec<u8> = if !use_rans {
            fast_a.iter().map(|&x| x as u8).collect()
        } else {
            Vec::new()
        };

        // Compress adaptive int columns + contract_end + raw_cols + raw_dicts in parallel with DAG + rANS!
        if !use_rans {
            raw_cols.push(("birth_date".to_string(), pack_u16_transposed(&bdates)));
            raw_cols.push(("height_num".to_string(), pack_u16_transposed(&heights)));
            raw_cols.push(("ca".to_string(), pack_u16_transposed(&cas)));
            raw_cols.push(("left_foot".to_string(), lfoot));
            raw_cols.push(("right_foot".to_string(), rfoot));
            raw_cols.push(("pa_diff".to_string(), pack_i16_transposed(&pa_diffs)));
            raw_cols.push(("rep_current".to_string(), pack_i32_transposed(&rep_curr)));
            raw_cols.push(("rep_home".to_string(), pack_i32_transposed(&rep_home)));
            raw_cols.push(("rep_world".to_string(), pack_i32_transposed(&rep_world)));
            raw_cols.push(("rep_bucket".to_string(), rep_bucket));
            let mut sk_ba = Vec::new();
            for &orig_i in &order {
                match skills_slices_raw[orig_i] {
                    None => sk_ba.push(0),
                    Some(sl) => {
                        sk_ba.push(sl.len() as u8);
                        sk_ba.extend_from_slice(sl);
                    }
                }
            }
            raw_cols.push(("skill_ids".to_string(), sk_ba));
            for k in 0..14 {
                raw_cols.push((format!("pos_{k}"), pos_sorted[k].clone()));
            }
            for k in 0..ATTR_VEC_LEN {
                raw_cols.push((format!("a_{k}"), attr_sorted[k].clone()));
            }
            for (pi_u8, pcol) in non_alias_pers.iter().zip(non_alias_pers_cols.iter()) {
                raw_cols.push((format!("p_{pi_u8}"), pcol.clone()));
            }
        } else {
            // Parallelize all 6 independent rANS / domain column groups (CA+bdate, feet, pa, reps, pos, height+skills)!
            let ages_num: Vec<u8> = ages_b.iter().map(|&b| if b == 0xFF { 25 } else { b }).collect();
            let (regimes, _) = dag::compute_regimes_8(&pos_sorted, n);

            let (g0, g1, g2, (g3_cols, w_rc_fit), g4, (g5_cols, sk_len_esc_opt)) = std::thread::scope(|s| {
                let cas_r = &cas;
                let bdates_r = &bdates;
                let rfoot_r = &rfoot;
                let lfoot_r = &lfoot;
                let ages_b_r = &ages_b;
                let ages_num_r = &ages_num;
                let pa_diffs_r = &pa_diffs;
                let club_idxs_r = &club_idxs;
                let crep_q_r = &crep_q;
                let rep_curr_r = &rep_curr;
                let rep_home_r = &rep_home;
                let rep_world_r = &rep_world;
                let rep_bucket_r = &rep_bucket;
                let pos_sorted_r = &pos_sorted;
                let regimes_r = &regimes;
                let heights_r = &heights;
                let order_r = &order;
                let flags_r = &flags;
                let skills_r = &skills_slices_raw;

                // Group 0: CA + birth_date (hi + lo)
                let h0 = s.spawn(move || {
                    let mut out: Vec<(&'static str, Vec<u8>)> = Vec::with_capacity(4);
                    let mut ca_u8 = vec![0u8; n];
                    let mut ca_exc = Vec::new();
                    let mut bd_hi = vec![0u8; n];
                    let mut bd_lo = vec![0u8; n];
                    let mut bd_ctxs = vec![0u16; n];
                    for i in 0..n {
                        let cv = cas_r[i];
                        if cv <= 255 {
                            ca_u8[i] = cv as u8;
                        } else {
                            ca_u8[i] = 255;
                            ca_exc.push((i as u32, cv as i32));
                        }
                        let bd = bdates_r[i];
                        bd_lo[i] = (bd & 0xFF) as u8;
                        bd_hi[i] = (bd >> 8) as u8;
                        bd_ctxs[i] = (cv / 25).min(7);
                    }
                    out.push(("ca", cm::compress_optimal(&ca_u8)));
                    if !ca_exc.is_empty() { out.push(("ca_exc", pack_sparse_exc(&ca_exc))); }
                    let mut bd_hi_d = vec![0u8; n];
                    let mut prev_h = 0u8;
                    for i in 0..n {
                        bd_hi_d[i] = bd_hi[i].wrapping_sub(prev_h);
                        prev_h = bd_hi[i];
                    }
                    let bh_c0 = cm::compress_optimal(&bd_hi_d);
                    let bh_c1 = cm::compress_optimal(&bd_hi);
                    let bh_c2 = rans::pack_rans_blob(&bd_hi, &bd_ctxs, 256, 8);
                    let mut bdate_hi_blob = Vec::new();
                    if bh_c0.len() <= bh_c1.len() && bh_c0.len() <= bh_c2.len() {
                        bdate_hi_blob.push(0);
                        bdate_hi_blob.extend_from_slice(&bh_c0);
                    } else if bh_c1.len() <= bh_c2.len() {
                        bdate_hi_blob.push(1);
                        bdate_hi_blob.extend_from_slice(&bh_c1);
                    } else {
                        bdate_hi_blob.push(2);
                        bdate_hi_blob.extend_from_slice(&bh_c2);
                    }
                    out.push(("bdate_hi", bdate_hi_blob));
                    out.push(("bdate_lo", cm::compress_fast(&bd_lo)));
                    out
                });

                // Group 1: Feet rANS
                let h1 = s.spawn(move || {
                    let mut out: Vec<(&'static str, Vec<u8>)> = Vec::with_capacity(4);
                    let mut rf_syms = vec![0u8; n];
                    let mut rf_exc = Vec::new();
                    let mut lf_syms = vec![0u8; n];
                    let mut lf_exc = Vec::new();
                    let mut lf_ctxs = vec![0u16; n];
                    for i in 0..n {
                        let rv = rfoot_r[i];
                        if rv <= 20 { rf_syms[i] = rv; } else { rf_syms[i] = 20; rf_exc.push((i as u32, rv as i32)); }
                        lf_ctxs[i] = if rf_syms[i] == 20 { 5 } else { (rf_syms[i] >> 2) as u16 };
                        let lv = lfoot_r[i];
                        if lv <= 20 { lf_syms[i] = lv; } else { lf_syms[i] = 20; lf_exc.push((i as u32, lv as i32)); }
                    }
                    let zctx = vec![0u16; n];
                    out.push(("right_foot", rans::pack_rans_blob(&rf_syms, &zctx, 21, 1)));
                    out.push(("left_foot", rans::pack_rans_blob(&lf_syms, &lf_ctxs, 21, 6)));
                    if !rf_exc.is_empty() { out.push(("rf_exc", pack_sparse_exc(&rf_exc))); }
                    if !lf_exc.is_empty() { out.push(("lf_exc", pack_sparse_exc(&lf_exc))); }
                    out
                });

                // Group 2: pa_diff | age
                let h2 = s.spawn(move || {
                    let mut out: Vec<(&'static str, Vec<u8>)> = Vec::with_capacity(2);
                    let mut pa_syms = vec![0u8; n];
                    let mut pa_ctxs = vec![0u16; n];
                    let mut pa_exc = Vec::new();
                    for i in 0..n {
                        let ab = ages_b_r[i];
                        pa_ctxs[i] = if ab == 0xFF { 11 } else { (((ab as i32 - 15) >> 1).clamp(0, 11)) as u16 };
                        let d = pa_diffs_r[i];
                        if d == INT16_NONE { pa_syms[i] = 128; }
                        else if (0..=127).contains(&d) { pa_syms[i] = d as u8; }
                        else { pa_syms[i] = 0; pa_exc.push((i as u32, d as i32)); }
                    }
                    out.push(("pa_diff", rans::pack_rans_blob(&pa_syms, &pa_ctxs, 129, 12)));
                    if !pa_exc.is_empty() { out.push(("pa_exc", pack_sparse_exc(&pa_exc))); }
                    out
                });

                // Group 3: Reputations (rep_current, rep_home, rep_world, rep_bucket)
                let h3 = s.spawn(move || {
                    let mut out: Vec<(&'static str, Vec<u8>)> = Vec::with_capacity(8);
                    let mut w_fit = [0i16; 4];
                    let creps_p: Vec<i32> = (0..n)
                        .map(|i| if n_clubs == 0 || crep_q_r[club_idxs_r[i] as usize] == 255 { 0 } else { crep_q_r[club_idxs_r[i] as usize] as i32 })
                        .collect();
                    let mut rc_q = vec![201u8; n];
                    let mut rc_exc: Vec<(u32, i32)> = Vec::new();
                    for i in 0..n {
                        let v = rep_curr_r[i];
                        if v == INT32_NONE { rc_q[i] = 201; }
                        else if (0..=10000).contains(&v) && (v % 50) == 0 { rc_q[i] = (v / 50) as u8; }
                        else { rc_q[i] = (v / 50).clamp(0, 200) as u8; rc_exc.push((i as u32, v)); }
                    }
                    let step = (n / 4000).max(1);
                    let sub_rc: Vec<usize> = (0..n).step_by(step).filter(|&i| rc_q[i] <= 200).collect();
                    if sub_rc.len() >= 20 {
                        let mut ata = vec![vec![0.0f64; 4]; 4];
                        let mut aty = vec![0.0f64; 4];
                        for &i in &sub_rc {
                            let xs = [1.0, cas_r[i] as f64, creps_p[i] as f64, ages_num_r[i] as f64];
                            let y = rc_q[i] as f64;
                            for r in 0..4 {
                                aty[r] += xs[r] * y;
                                for c in r..4 { ata[r][c] += xs[r] * xs[c]; }
                            }
                        }
                        for r in 0..4 {
                            for c in 0..r { ata[r][c] = ata[c][r]; }
                            ata[r][r] += 1.0;
                        }
                        let w = dag::solve_linear(&ata, &aty);
                        for k in 0..4 {
                            w_fit[k] = (w[k] * 256.0).round().clamp(-32767.0, 32767.0) as i16;
                        }
                    }
                    let mut rc_res = vec![0u8; n];
                    let mut rc_ctxs = vec![0u16; n];
                    let (w0, w1, w2, w3) = (w_fit[0] as i32, w_fit[1] as i32, w_fit[2] as i32, w_fit[3] as i32);
                    let mut rc_exc_set = vec![false; n];
                    for &(idx, _) in &rc_exc { rc_exc_set[idx as usize] = true; }
                    for i in 0..n {
                        rc_ctxs[i] = (cas_r[i] / 25).min(7);
                        let q = rc_q[i];
                        if q > 200 {
                            rc_res[i] = 255;
                        } else {
                            let pr = ((w0 + w1 * (cas_r[i] as i32) + w2 * creps_p[i] + w3 * (ages_num_r[i] as i32) + 128) >> 8).clamp(0, 200);
                            let d = (q as i32 - pr) + 127;
                            if (0..=254).contains(&d) {
                                rc_res[i] = d as u8;
                            } else {
                                rc_res[i] = 127;
                                if !rc_exc_set[i] { rc_exc.push((i as u32, rep_curr_r[i])); }
                            }
                        }
                    }
                    out.push(("rep_current", rans::pack_rans_blob(&rc_res, &rc_ctxs, 256, 8)));
                    if !rc_exc.is_empty() {
                        rc_exc.sort_unstable_by_key(|t| t.0);
                        out.push(("rc_exc", pack_sparse_exc(&rc_exc)));
                    }

                    let mut rh_res = vec![0u8; n];
                    let mut rh_ctxs = vec![0u16; n];
                    let mut rh_exc = Vec::new();
                    for i in 0..n {
                        let qc = rc_q[i];
                        rh_ctxs[i] = if qc > 200 { 7 } else { ((qc / 25).min(7)) as u16 };
                        let vh = rep_home_r[i];
                        if vh == INT32_NONE { rh_res[i] = 255; }
                        else if qc > 200 { rh_res[i] = 127; rh_exc.push((i as u32, vh)); }
                        else if (0..=10000).contains(&vh) && (vh % 50) == 0 {
                            let d = (vh / 50 - qc as i32) + 127;
                            if (0..=254).contains(&d) { rh_res[i] = d as u8; }
                            else { rh_res[i] = 127; rh_exc.push((i as u32, vh)); }
                        } else {
                            let d = ((vh / 50 - qc as i32) + 127).clamp(0, 254);
                            rh_res[i] = d as u8;
                            rh_exc.push((i as u32, vh));
                        }
                    }
                    out.push(("rep_home", rans::pack_rans_blob(&rh_res, &rh_ctxs, 256, 8)));
                    if !rh_exc.is_empty() { out.push(("rh_exc", pack_sparse_exc(&rh_exc))); }

                    let mut rw_syms = vec![0u8; n];
                    let mut rw_ctxs = vec![0u16; n];
                    let mut rw_exc = Vec::new();
                    for i in 0..n {
                        let qc = rc_q[i];
                        rw_ctxs[i] = if qc > 200 { 20 } else { ((qc / 10).min(19)) as u16 };
                        let vw = rep_world_r[i];
                        if vw == INT32_NONE { rw_syms[i] = 201; }
                        else if (0..=10000).contains(&vw) && (vw % 50) == 0 { rw_syms[i] = (vw / 50) as u8; }
                        else { rw_syms[i] = (vw / 50).clamp(0, 200) as u8; rw_exc.push((i as u32, vw)); }
                    }
                    out.push(("rep_world", rans::pack_rans_blob(&rw_syms, &rw_ctxs, 202, 21)));
                    if !rw_exc.is_empty() { out.push(("rw_exc", pack_sparse_exc(&rw_exc))); }

                    let mut rb_syms = vec![0u8; n];
                    let mut rb_ctxs = vec![0u16; n];
                    let mut rb_exc = Vec::new();
                    for i in 0..n {
                        rb_ctxs[i] = (cas_r[i] / 10).min(19);
                        let s = rep_bucket_r[i] as i8;
                        if s == INT8_NONE { rb_syms[i] = 128; }
                        else if s >= 0 { rb_syms[i] = s as u8; }
                        else { rb_syms[i] = 0; rb_exc.push((i as u32, s as i32)); }
                    }
                    out.push(("rep_bucket", rans::pack_rans_blob(&rb_syms, &rb_ctxs, 129, 20)));
                    if !rb_exc.is_empty() { out.push(("rb_exc", pack_sparse_exc(&rb_exc))); }
                    (out, w_fit)
                });

                // Group 4: POS(14) Unique-Mask Dict vs Chain Bitmask + Conditional Values rANS
                let h4 = s.spawn(move || {
                    let mut out: Vec<(&'static str, Vec<u8>)> = Vec::with_capacity(3);
                    let mut pos_exc = Vec::new();
                    let mut pos_clean = pos_sorted_r.clone();
                    for k in 0..14 {
                        for i in 0..n {
                            let v = pos_clean[k][i];
                            if v < 1 || v > 20 {
                                pos_exc.push(((k * n + i) as u32, v as i32));
                                pos_clean[k][i] = if v < 1 { 1 } else { 20 };
                            }
                        }
                    }
                    let pos_bits: Vec<Vec<u8>> = (0..14)
                        .map(|k| pos_clean[k].iter().map(|&v| if v > 1 { 1 } else { 0 }).collect())
                        .collect();
                    let mut b_syms = vec![0u8; 14 * n];
                    let mut b_ctxs = vec![0u16; 14 * n];
                    let mut ctx_off = 0usize;
                    let mut wpos = 0usize;
                    for &(k, parents) in &POS_CHAIN {
                        b_syms[wpos..wpos + n].copy_from_slice(&pos_bits[k]);
                        if parents.is_empty() {
                            for i in 0..n { b_ctxs[wpos + i] = ctx_off as u16; }
                        } else {
                            for i in 0..n {
                                let mut cm_b = 0usize;
                                for (pi_k, &pk) in parents.iter().enumerate() {
                                    if pos_bits[pk][i] != 0 { cm_b |= 1 << pi_k; }
                                }
                                b_ctxs[wpos + i] = (ctx_off + cm_b) as u16;
                            }
                        }
                        wpos += n;
                        ctx_off += 1 << parents.len();
                    }
                    let mut m14 = vec![0u16; n];
                    for k in 0..14 {
                        let bit = 1u16 << k;
                        let pb = &pos_bits[k];
                        for i in 0..n {
                            if pb[i] != 0 { m14[i] |= bit; }
                        }
                    }
                    let mut uniq_m: Vec<u16> = m14.clone();
                    uniq_m.sort_unstable();
                    uniq_m.dedup();
                    let n_um = uniq_m.len();
                    let mut m2id: HashMap<u16, u32> = HashMap::with_capacity(n_um);
                    for (idx, &mv) in uniq_m.iter().enumerate() {
                        m2id.insert(mv, idx as u32);
                    }
                    let m_ids: Vec<u32> = m14.iter().map(|mv| m2id[mv]).collect();
                    let u64s: Vec<i64> = uniq_m.iter().map(|&v| v as i64).collect();
                    let c_utbl = cm::compress_optimal(&pack_delta_varint(&u64s));
                    let c_mids = pack_idx_opt(&m_ids, n_um.max(1));
                    let mut pm_dict_blob = Vec::with_capacity(10 + c_utbl.len() + c_mids.len());
                    pm_dict_blob.push(0xFF);
                    pm_dict_blob.push(0x01);
                    pm_dict_blob.extend_from_slice(&(n_um as u32).to_le_bytes());
                    pm_dict_blob.extend_from_slice(&(c_utbl.len() as u32).to_le_bytes());
                    pm_dict_blob.extend_from_slice(&c_utbl);
                    pm_dict_blob.extend_from_slice(&c_mids);
                    let pm_chain_blob = rans::pack_rans_blob(&b_syms, &b_ctxs, 2, ctx_off);
                    if pm_dict_blob.len() <= pm_chain_blob.len() {
                        out.push(("pos_mask", pm_dict_blob));
                    } else {
                        out.push(("pos_mask", pm_chain_blob));
                    }
                    let mut n_act = vec![0u8; n];
                    for k in 0..14 {
                        for i in 0..n { n_act[i] += pos_bits[k][i]; }
                    }
                    let mut v_syms = Vec::new();
                    let mut v_ctxs = Vec::new();
                    for k in 0..14 {
                        let k5 = (k * 5) as u16;
                        for i in 0..n {
                            let v = pos_clean[k][i];
                            if v > 1 {
                                v_syms.push(v - 2);
                                v_ctxs.push(k5 + (n_act[i] - 1).min(4) as u16);
                            }
                        }
                    }
                    out.push(("pos_vals", rans::pack_rans_blob(&v_syms, &v_ctxs, 19, 70)));
                    if !pos_exc.is_empty() { out.push(("pos_exc", pack_sparse_exc(&pos_exc))); }
                    out
                });

                // Group 5: height_num + skill_ids rANS
                let h5 = s.spawn(move || {
                    let mut out: Vec<(&'static str, Vec<u8>)> = Vec::with_capacity(4);
                    let mut h_off = vec![0u8; n];
                    let mut ht_exc = Vec::new();
                    let mut ht_ctxs = vec![0u16; n];
                    for i in 0..n {
                        ht_ctxs[i] = regimes_r[i] as u16;
                        let hv = heights_r[i];
                        if (100..=355).contains(&hv) {
                            h_off[i] = (hv - 100) as u8;
                        } else {
                            h_off[i] = 80;
                            ht_exc.push((i as u32, hv as i32));
                        }
                    }
                    out.push(("height_num", rans::pack_rans_blob(&h_off, &ht_ctxs, 256, 8)));
                    if !ht_exc.is_empty() { out.push(("ht_exc", pack_sparse_exc(&ht_exc))); }
                    let mut sk_lens = Vec::new();
                    let mut sk_lctx = Vec::new();
                    let mut sk_len_esc = Vec::new();
                    let mut sk_tids = Vec::new();
                    let mut sk_tctx = Vec::new();
                    let mut max_tid = 0u8;
                    for (pos_i, &orig_i) in order_r.iter().enumerate() {
                        if (flags_r[pos_i] & FLAG_SKILLS_NONE) != 0 { continue; }
                        let sk = skills_r[orig_i].unwrap_or(&[]);
                        sk_lctx.push((cas_r[pos_i] / 20).min(9));
                        if sk.len() < 15 {
                            sk_lens.push(sk.len() as u8);
                        } else {
                            sk_lens.push(15);
                            sk_len_esc.push(sk.len() as u8);
                        }
                        let reg = (regimes_r[pos_i] as u16).min(7);
                        for &b in sk {
                            sk_tids.push(b);
                            sk_tctx.push(reg);
                            if b > max_tid { max_tid = b; }
                        }
                    }
                    if !sk_lens.is_empty() {
                        out.push(("sk_lens", rans::pack_rans_blob(&sk_lens, &sk_lctx, 16, 10)));
                    }
                    if !sk_tids.is_empty() {
                        out.push(("sk_tids", rans::pack_rans_blob(&sk_tids, &sk_tctx, (max_tid as usize) + 1, 8)));
                    }
                    (out, if sk_len_esc.is_empty() { None } else { Some(sk_len_esc) })
                });

                (h0.join().unwrap(), h1.join().unwrap(), h2.join().unwrap(), h3.join().unwrap(), h4.join().unwrap(), h5.join().unwrap())
            });

            w_rc = w_rc_fit;
            for (k, v) in g0.into_iter().chain(g1).chain(g2).chain(g3_cols).chain(g4).chain(g5_cols) {
                cols.insert(k.to_string(), v);
            }
            if let Some(esc) = sk_len_esc_opt {
                raw_cols.push(("sk_len_esc".to_string(), esc));
            }

            // 6. 8-Regime OMP-10 Predictive DAG on ATTRS(54) + PERS(non-alias)
            let mut targets_raw: Vec<Vec<u8>> = attr_sorted;
            targets_raw.extend(non_alias_pers_cols);
            let mut prio: Vec<usize> = fast_a.to_vec();
            for &ai in &pers_aliases {
                if ai >= 0 { prio.push(ai as usize); }
            }
            let dag_enc = dag::encode_dag(
                n, &cas, &ages_num, &heights, &lfoot, &rfoot, &pos_sorted, &targets_raw, &prio,
            );
            dag_order = dag_enc.dag_order;
            cols.insert("dag_weights".to_string(), dag_enc.dag_weights);
            cols.insert("dag_tables".to_string(), dag_enc.dag_tables);
            if !dag_enc.exc.is_empty() {
                cols.insert("dag_exc".to_string(), pack_sparse_exc(&dag_enc.exc));
            }
            for (ti, st) in dag_enc.streams.into_iter().enumerate() {
                cols.insert(format!("d_{ti}"), st);
            }
        }

        // Parallel compression of names + uid lanes + contextual adaptive ints + raw streams + dicts across CPU threads!
        let mut comp_cols: Vec<(String, Vec<u8>)> = Vec::new();
        let mut comp_dicts: Vec<(String, Vec<u8>)> = Vec::new();
        let (mut c_val, mut c_wage, mut c_rcn, mut c_lp, mut c_cend) =
            (Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new());
        let (mut c_nf, mut c_nr, mut c_uid, mut c_sdiff) =
            (Vec::new(), Vec::new(), Vec::new(), Vec::new());
        let (mut c_club, mut c_natexc, mut c_hgcids) = (Vec::new(), Vec::new(), Vec::new());

        let val_ctxs: Vec<u16> = cas.iter().map(|&c| (c / 16).min(12)).collect();
        let wage_ctxs: Vec<u16> = (0..n)
            .map(|i| if (flags[i] & FLAG_IS_FREE) != 0 { 0 } else { 1 + (cas[i] / 16).min(12) })
            .collect();

        // Pool all independent byte-stream jobs into parallel threads
        let n_threads = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(4).min(8);
        let rc_cols_ref = &raw_cols;
        let rc_dicts_ref = &raw_dicts;
        let values_ref = &values;
        let wages_ref = &wages_wk;
        let val_ctxs_ref = &val_ctxs;
        let wage_ctxs_ref = &wage_ctxs;
        let rcs_ref = &rc_sparse;
        let lpv_ref = &lp_vals;
        let cends_ref = &cends;
        let nf_ref = &name_first_slices;
        let nr_ref = &name_rest_slices;
        let uids_ref = &uids;
        let sdiff_ref = &suid_diffs;
        let cidxs_ref = &club_idxs;
        let nexc_ref = &nat_exc_arr;
        let hgc_ref = &hgc_ids_vec;

        std::thread::scope(|s| {
            let h_nf = s.spawn(move || pack_names_col(nf_ref));
            let h_nr = s.spawn(move || pack_names_col(nr_ref));
            let h_club = s.spawn(move || pack_idx_opt(cidxs_ref, n_clubs.max(1)));
            let h_nexc = s.spawn(move || pack_idx_opt(nexc_ref, n_nat_dict));
            let h_hgc = s.spawn(move || if hgc_bin { pack_idx_opt(hgc_ref, hgc_ids_card) } else { Vec::new() });
            let h_uid = s.spawn(move || pack_i64_lanes(uids_ref, true));
            let h_sdiff = s.spawn(move || {
                let c_d = pack_i64_lanes(sdiff_ref, true);
                let c_r = pack_i64_lanes(sdiff_ref, false);
                let (flag, best) = if c_d.len() <= c_r.len() { (1u8, c_d) } else { (0u8, c_r) };
                let mut out = Vec::with_capacity(2 + best.len());
                out.push(0xFE);
                out.push(flag);
                out.extend_from_slice(&best);
                out
            });
            let h_val = s.spawn(move || pack_int_adaptive_ctx(values_ref, val_ctxs_ref, 13));
            let h_wage = s.spawn(move || pack_int_adaptive_ctx(wages_ref, wage_ctxs_ref, 14));
            let h_rcn = s.spawn(move || if rcs_ref.is_empty() { Vec::new() } else { pack_int_adaptive(rcs_ref) });
            let h_lp = s.spawn(move || if lpv_ref.is_empty() { Vec::new() } else { pack_int_adaptive(lpv_ref) });
            let h_cend = s.spawn(move || pack_u16_dict(cends_ref));

            let total_jobs = rc_cols_ref.len() + rc_dicts_ref.len();
            let mut chunk_handles = Vec::new();
            let workers = n_threads.max(2);
            for w_id in 0..workers {
                chunk_handles.push(s.spawn(move || {
                    let mut out_c = Vec::new();
                    let mut out_d = Vec::new();
                    let mut idx = w_id;
                    while idx < total_jobs {
                        if idx < rc_cols_ref.len() {
                            let (ref k, ref v) = rc_cols_ref[idx];
                            out_c.push((k.clone(), cm::compress_optimal(v)));
                        } else {
                            let di = idx - rc_cols_ref.len();
                            let (ref k, ref v) = rc_dicts_ref[di];
                            out_d.push((k.clone(), cm::compress_optimal(v)));
                        }
                        idx += workers;
                    }
                    (out_c, out_d)
                }));
            }

            c_nf = h_nf.join().unwrap();
            c_nr = h_nr.join().unwrap();
            c_club = h_club.join().unwrap();
            c_natexc = h_nexc.join().unwrap();
            c_hgcids = h_hgc.join().unwrap();
            c_uid = h_uid.join().unwrap();
            c_sdiff = h_sdiff.join().unwrap();
            c_val = h_val.join().unwrap();
            c_wage = h_wage.join().unwrap();
            c_rcn = h_rcn.join().unwrap();
            c_lp = h_lp.join().unwrap();
            c_cend = h_cend.join().unwrap();
            for ch in chunk_handles {
                let (oc, od) = ch.join().unwrap();
                comp_cols.extend(oc);
                comp_dicts.extend(od);
            }
        });

        cols.insert("club".to_string(), c_club);
        cols.insert("nat_exc".to_string(), c_natexc);
        if hgc_bin { cols.insert("hgc_ids".to_string(), c_hgcids); }
        cols.insert("name_first".to_string(), c_nf);
        cols.insert("name_rest".to_string(), c_nr);
        cols.insert("uid".to_string(), c_uid);
        cols.insert("save_uid_diff".to_string(), c_sdiff);
        cols.insert("value_num".to_string(), c_val);
        cols.insert("wage_wk_num".to_string(), c_wage);
        cols.insert("rc_num".to_string(), c_rcn);
        cols.insert("loan_parent".to_string(), c_lp);
        cols.insert("contract_end".to_string(), c_cend);
        for (k, v) in comp_cols {
            cols.insert(k, v);
        }
        let mut dicts = HashMap::with_capacity(comp_dicts.len());
        for (k, v) in comp_dicts {
            dicts.insert(k, v);
        }

        Ok(Self {
            count: n,
            club_count: n_clubs,
            meta_json,
            age_derived,
            game_ymd,
            use_rans,
            min_pos_rating: 15,
            pers_aliases,
            non_alias_pers,
            dag_order,
            hgc_bin,
            hgc_ext_n,
            hgc_ids_n,
            nat_exc_n,
            rc_sparse_n,
            rci_n,
            lp_sparse,
            lp_sparse_n,
            avgr_sparse_n,
            ga_sparse,
            ga_sparse_n,
            w_rc,
            cols,
            dicts,
            derived_cols: HashMap::new(),
            derived_roles_nul: Vec::new(),
            derived_sigs: HashMap::new(),
            stats_block: None,
            stats_cache: Mutex::new((0, None)),
            clubs_meta: Mutex::new(None),
            club_colors: Mutex::new(None),
            clubs_cache: Mutex::new((0, None)),
        })
    }

    // ---- Native update_season_stats ----

    pub fn update_season_stats(
        &mut self,
        suids: &[i64],
        caps_in: &[u16],
        apps_in: &[u16],
        goals_in: &[u16],
        assists_in: &[u16],
        avgr_in: &[i16],
        avgr_valid: &[u8],
    ) {
        let n = self.count;
        if n == 0 { return; }
        let m_in = suids.len()
            .min(caps_in.len())
            .min(apps_in.len())
            .min(goals_in.len())
            .min(assists_in.len())
            .min(avgr_in.len())
            .min(avgr_valid.len());
        let mut map: HashMap<i64, usize> = HashMap::with_capacity(m_in);
        for (j, &su) in suids[..m_in].iter().enumerate() {
            map.insert(su, j);
        }
        let uids = self.dec_uids();
        let diffs = self.dec_save_uid_diffs();
        let mut flags = self.dec_flags();
        let mut caps = self.dec_u16("caps");
        let mut apps = self.dec_u16("apps");
        let mut goals = self.dec_goals_or_assists("goals", Some(&apps));
        let mut assists = self.dec_goals_or_assists("assists", Some(&apps));
        let mut avgrs = self.dec_avg_rating(Some(&flags));

        for i in 0..n {
            if let Some(&j) = map.get(&uids[i].wrapping_add(diffs[i])) {
                caps[i] = caps_in[j];
                apps[i] = apps_in[j];
                goals[i] = goals_in[j];
                assists[i] = assists_in[j];
                if avgr_valid[j] != 0 {
                    flags[i] &= !FLAG_AVGR_NONE;
                    avgrs[i] = avgr_in[j];
                } else {
                    flags[i] |= FLAG_AVGR_NONE;
                    avgrs[i] = 0;
                }
            }
        }

        let avgr_sp: Vec<i16> = (0..n).filter(|&i| (flags[i] & FLAG_AVGR_NONE) == 0).map(|i| avgrs[i]).collect();
        self.avgr_sparse_n = avgr_sp.len() as u32;
        self.ga_sparse = (0..n).all(|i| apps[i] > 0 || (goals[i] == 0 && assists[i] == 0));
        if self.ga_sparse {
            let g_sp: Vec<u16> = (0..n).filter(|&i| apps[i] > 0).map(|i| goals[i]).collect();
            let a_sp: Vec<u16> = (0..n).filter(|&i| apps[i] > 0).map(|i| assists[i]).collect();
            self.ga_sparse_n = g_sp.len() as u32;
            self.cols.insert("goals".to_string(), cm::compress_fast(&pack_u16_transposed(&g_sp)));
            self.cols.insert("assists".to_string(), cm::compress_fast(&pack_u16_transposed(&a_sp)));
        } else {
            self.ga_sparse_n = n as u32;
            self.cols.insert("goals".to_string(), cm::compress_fast(&pack_u16_transposed(&goals)));
            self.cols.insert("assists".to_string(), cm::compress_fast(&pack_u16_transposed(&assists)));
        }
        self.cols.insert("caps".to_string(), cm::compress_fast(&pack_u16_transposed(&caps)));
        self.cols.insert("apps".to_string(), cm::compress_fast(&pack_u16_transposed(&apps)));
        self.cols.insert("avg_rating".to_string(), cm::compress_fast(&pack_i16_transposed(&avgr_sp)));
        self.cols.insert("flags".to_string(), cm::compress_fast(&flags));
        self.release_stats_cache();
        self.release_clubs_cache();
    }

    // ---- Native O(log N) uid binary search ----

    pub fn find_uid(&self, target: i64) -> i64 {
        let uids = self.dec_uids();
        match uids.binary_search(&target) {
            Ok(pos) => pos as i64,
            Err(_) => -1,
        }
    }

    // ---- Native numeric column decode (returns Vec<i64> + sentinel none_val) ----

    pub fn dec_col_i64_and_none(&self, col_code: u32, sub_idx: u32) -> Option<(Vec<i64>, Option<i64>)> {
        let n = self.count;
        match col_code {
            1 => Some((self.dec_uids(), None)),
            2 => Some((self.dec_ages_bytes().into_iter().map(|b| b as i64).collect(), Some(0xFF))),
            3 => Some((self.dec_ca().into_iter().map(|v| v as i64).collect(), None)),
            4 => Some((self.dec_pa(None, None).into_iter().map(|v| v as i64).collect(), Some(-1))),
            5 => {
                let ca = self.dec_ca();
                let pa = self.dec_pa(Some(&ca), None);
                Some(((0..n).map(|i| ((pa[i] as i64) - (ca[i] as i64)).max(0)).collect(), None))
            }
            6 => Some((self.dec_value_num(None), Some(-1))),
            7 => Some((self.dec_wage_wk_num(None, None), None)),
            8 => {
                let fb = self.dec_flags();
                let rc = self.dec_rc_num(Some(&fb));
                Some(((0..n).map(|i| if (fb[i] & FLAG_RC_NONE) != 0 { INT64_NONE } else { rc[i] }).collect(), Some(INT64_NONE)))
            }
            9 => Some((self.dec_birth_date(None).into_iter().map(|v| v as i64).collect(), Some(0))),
            10 => Some((self.dec_u16("contract_end").into_iter().map(|v| v as i64).collect(), Some(0))),
            11 => Some((self.dec_heights(None).into_iter().map(|v| v as i64).collect(), None)),
            12 => Some((self.dec_feet().0.into_iter().map(|v| v as i64).collect(), None)),
            13 => Some((self.dec_feet().1.into_iter().map(|v| v as i64).collect(), None)),
            14 => Some((self.dec_u16("caps").into_iter().map(|v| v as i64).collect(), None)),
            15 => Some((self.dec_u16("apps").into_iter().map(|v| v as i64).collect(), None)),
            16 => Some((self.dec_goals_or_assists("goals", None).into_iter().map(|v| v as i64).collect(), None)),
            17 => Some((self.dec_goals_or_assists("assists", None).into_iter().map(|v| v as i64).collect(), None)),
            18 => {
                let fb = self.dec_flags();
                let ar = self.dec_avg_rating(Some(&fb));
                Some(((0..n).map(|i| if (fb[i] & FLAG_AVGR_NONE) != 0 { INT64_NONE } else { ar[i] as i64 }).collect(), Some(INT64_NONE)))
            }
            19 => Some((self.dec_rep_current(None, None).0.into_iter().map(|v| v as i64).collect(), Some(INT32_NONE as i64))),
            20 => Some((self.dec_rep_home(None).into_iter().map(|v| v as i64).collect(), Some(INT32_NONE as i64))),
            21 => Some((self.dec_rep_world(None).into_iter().map(|v| v as i64).collect(), Some(INT32_NONE as i64))),
            22 => Some((self.dec_rep_bucket(None).into_iter().map(|v| v as i64).collect(), Some(INT16_NONE as i64))),
            23 => {
                let ci = self.dec_club_idxs();
                let cr = self.dec_club_reps();
                Some(((0..n).map(|i| cr.get(ci[i] as usize).copied().unwrap_or(INT32_NONE) as i64).collect(), Some(INT32_NONE as i64)))
            }
            24 => Some((self.dec_derived_i16("dev_pct").into_iter().map(|v| v as i64).collect(), Some(DEV_NONE as i64))),
            25 => Some((self.dec_derived_i16("ga_dev_pct").into_iter().map(|v| v as i64).collect(), Some(DEV_NONE as i64))),
            26 => Some((self.dec_derived_i16("proj_ca").into_iter().map(|v| v as i64).collect(), Some(DEV_NONE as i64))),
            27 => Some((self.dec_derived_i16("best_ip_score").into_iter().map(|v| v as i64).collect(), Some(SCORE_NONE as i64))),
            28 => Some((self.dec_derived_i16("best_oop_score").into_iter().map(|v| v as i64).collect(), Some(SCORE_NONE as i64))),
            29 => Some((self.dec_derived_i16("pure_ip_score").into_iter().map(|v| v as i64).collect(), Some(SCORE_NONE as i64))),
            30 => Some((self.dec_derived_i16("pure_oop_score").into_iter().map(|v| v as i64).collect(), Some(SCORE_NONE as i64))),
            31 => {
                if (sub_idx as usize) < ATTR_VEC_LEN {
                    Some((self.dec_attr_col(sub_idx as usize).into_iter().map(|v| v as i64).collect(), None))
                } else {
                    None
                }
            }
            32 => {
                if (sub_idx as usize) < N_PERS {
                    Some((self.dec_pers_col(sub_idx as usize).into_iter().map(|v| v as i64).collect(), None))
                } else {
                    None
                }
            }
            33 => {
                let sk = self.dec_skills_all(None, None, None);
                Some((sk.into_iter().map(|o| match o { Some(v) => v.len() as i64, None => -1 }).collect(), Some(-1)))
            }
            34 => Some((self.dec_pos_masks(None, None).into_iter().map(|v| v as i64).collect(), None)),
            35 => Some((self.dec_flags().into_iter().map(|v| v as i64).collect(), None)),
            36 => Some((self.dec_club_idxs().into_iter().map(|v| v as i64).collect(), None)),
            37 => Some((self.dec_nation_idxs().into_iter().map(|v| v as i64).collect(), None)),
            38 => Some((self.dec_loan_parent(None), Some(INT64_NONE))),
            39 => Some((unpack_idx_arr(&cm::decompress_optimal(self.col("hg_nation_ids")), n).into_iter().map(|v| v as i64).collect(), None)),
            40 => Some((unpack_idx_arr(&cm::decompress_optimal(self.col("squad_status")), n).into_iter().map(|v| v as i64).collect(), None)),
            _ => None,
        }
    }

    // ---- Native zero-pymalloc filter & bounded top-K sort ----

    pub fn filter_numeric_range(
        &self,
        col_code: u32,
        sub_idx: u32,
        has_lo: bool,
        lo_f: f64,
        has_hi: bool,
        hi_f: f64,
        scale: f64,
        mask: &mut [u8],
    ) -> bool {
        if !scale.is_finite() || scale <= 0.0 {
            return false;
        }
        let (arr, none_opt) = match self.dec_col_i64_and_none(col_code, sub_idx) {
            Some(x) => x,
            None => return false,
        };
        let eps = if scale == 1.0 { 0.0 } else { 1e-9 };
        let lo_s = lo_f / scale - eps;
        let hi_s = hi_f / scale + eps;
        let n = self.count.min(mask.len()).min(arr.len());
        match none_opt {
            None => {
                for i in 0..n {
                    if mask[i] != 0 {
                        let v = arr[i] as f64;
                        if (has_lo && v < lo_s) || (has_hi && v > hi_s) {
                            mask[i] = 0;
                        }
                    }
                }
            }
            Some(nv) => {
                for i in 0..n {
                    if mask[i] != 0 {
                        let vi = arr[i];
                        if vi == nv {
                            mask[i] = 0;
                        } else {
                            let v = vi as f64;
                            if (has_lo && v < lo_s) || (has_hi && v > hi_s) {
                                mask[i] = 0;
                            }
                        }
                    }
                }
            }
        }
        true
    }

    pub fn topk_from_mask(
        &self,
        col_code: u32,
        sub_idx: u32,
        mask: &[u8],
        k_need: usize,
        desc: bool,
        nulls_last: bool,
    ) -> Option<Vec<u32>> {
        let (arr, none_opt) = self.dec_col_i64_and_none(col_code, sub_idx)?;
        let n = self.count.min(mask.len()).min(arr.len());
        if k_need == 0 {
            return Some(Vec::new());
        }
        let mut null_idxs: Vec<u32> = Vec::new();
        if desc {
            // Min-heap of size k_need keeping largest (v, -i)
            let mut heap: BinaryHeap<Reverse<(i64, i64)>> = BinaryHeap::with_capacity(k_need + 1);
            for i in 0..n {
                if mask[i] == 0 { continue; }
                let v = arr[i];
                if let Some(nv) = none_opt {
                    if v == nv {
                        if null_idxs.len() < k_need { null_idxs.push(i as u32); }
                        continue;
                    }
                }
                let item = Reverse((v, -(i as i64)));
                if heap.len() < k_need {
                    heap.push(item);
                } else if let Some(&Reverse(top)) = heap.peek() {
                    if (v, -(i as i64)) > top {
                        heap.pop();
                        heap.push(item);
                    }
                }
            }
            let mut items: Vec<(i64, i64)> = heap.into_iter().map(|Reverse(t)| t).collect();
            items.sort_unstable_by(|a, b| b.0.cmp(&a.0).then_with(|| b.1.cmp(&a.1)));
            let mut out: Vec<u32> = items.into_iter().map(|(_, ni)| (-ni) as u32).collect();
            if out.len() < k_need && !null_idxs.is_empty() {
                let take = (k_need - out.len()).min(null_idxs.len());
                out.extend_from_slice(&null_idxs[..take]);
            }
            return Some(out);
        }

        // ASC: direct max-heap over (v, i) keeps smallest k_need (v, i) with zero -i64::MIN overflow!
        let mut heap: BinaryHeap<(i64, usize)> = BinaryHeap::with_capacity(k_need + 1);
        for i in 0..n {
            if mask[i] == 0 { continue; }
            let v = arr[i];
            if let Some(nv) = none_opt {
                if v == nv {
                    if null_idxs.len() < k_need { null_idxs.push(i as u32); }
                    continue;
                }
            }
            let key = (v, i);
            if heap.len() < k_need {
                heap.push(key);
            } else if let Some(&top) = heap.peek() {
                if key < top {
                    heap.pop();
                    heap.push(key);
                }
            }
        }
        let mut items: Vec<(i64, usize)> = heap.into_iter().collect();
        items.sort_unstable_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
        if none_opt.is_some() && !nulls_last {
            if null_idxs.len() >= k_need {
                return Some(null_idxs[..k_need].to_vec());
            }
            let rem = k_need - null_idxs.len();
            let mut out = null_idxs;
            out.extend(items.into_iter().take(rem).map(|(_, i)| i as u32));
            return Some(out);
        }
        let mut out: Vec<u32> = items.into_iter().map(|(_, i)| i as u32).collect();
        if out.len() < k_need && !null_idxs.is_empty() {
            let take = (k_need - out.len()).min(null_idxs.len());
            out.extend_from_slice(&null_idxs[..take]);
        }
        Some(out)
    }

    // ---- Native selective row hydration into 1 compact binary buffer (ONLY requested rows!) ----
    // Uses PredecodedExport with ZERO re-decompression when provided (`export_sqlite`),
    // or streaming low-RAM parallel selective decode (<3 MB peak RAM, ~6-15ms!) when `pre` is None!

    pub fn hydrate_packed(&self, idxs: &[u32], pre: Option<&PredecodedExport>) -> Vec<u8> {
        self.hydrate_packed_ex(idxs, pre, true, true)
    }

    pub fn hydrate_packed_ex(
        &self,
        idxs: &[u32],
        pre: Option<&PredecodedExport>,
        need_full_dag: bool,
        need_skills: bool,
    ) -> Vec<u8> {
        let n = self.count;
        if idxs.is_empty() || n == 0 {
            return 0u32.to_le_bytes().to_vec();
        }
        let valid_idxs: Vec<u32> = idxs.iter().copied().filter(|&i| (i as usize) < n).collect();
        let idxs = valid_idxs.as_slice();
        let m = idxs.len();
        if m == 0 {
            return 0u32.to_le_bytes().to_vec();
        }
        if let Some(p) = pre {
            return self.pack_hydrated_from_pre(idxs, p);
        }

        // Streaming low-RAM path for 1..200 rows: NEVER keeps all 60 44k-row Vecs alive simultaneously!
        let n_targets = ATTR_VEC_LEN + self.non_alias_pers.len();
        let cas = self.dec_ca();
        let bdates = self.dec_birth_date(Some(&cas));
        let ages_b = self.dec_ages_bytes_with(Some(&cas), Some(&bdates));
        let flags = self.dec_flags();

        let cas_m: Vec<u16> = idxs.iter().map(|&i| cas[i as usize]).collect();
        let bdates_m: Vec<u16> = idxs.iter().map(|&i| bdates[i as usize]).collect();
        let ages_m: Vec<u8> = idxs.iter().map(|&i| ages_b[i as usize]).collect();
        let flags_m: Vec<u8> = idxs.iter().map(|&i| flags[i as usize]).collect();
        drop(bdates);

        let mut pers_dag_idx = [usize::MAX; N_PERS];
        for pi in 0..N_PERS {
            let ai = self.pers_aliases[pi];
            if ai >= 0 {
                pers_dag_idx[pi] = ai as usize;
            } else if let Some(pos_p) = self.non_alias_pers.iter().position(|&x| x as usize == pi) {
                pers_dag_idx[pi] = ATTR_VEC_LEN + pos_p;
            }
        }

        let cas_r = &cas;
        let ages_r = &ages_b;
        let flags_r = &flags;
        let pdi_r = &pers_dag_idx;

        let (
            (heights_m, lfoot_m, rfoot_m, pcols_m, attrs_m, pers_m, skills_m),
            (
                uids_m, suids_m, names_m, cnames_m, cuids_m, creps_m, nat_m, hgn_m, hgc_m,
                vals_m, wwk_m, cends_m, sq_m, caps_m, apps_m, goals_m, assists_m, pcs_m,
                rc_m, rh_m, rw_m, rb_m, pas_m, lp_m, rcn_m, avgr_m, rci_m,
                dp_m, gdp_m, pca_m, bip_r_m, bip_s_m, boop_r_m, boop_s_m, pip_r_m, pip_s_m, poop_r_m, poop_s_m,
            ),
        ) = std::thread::scope(|s| {
            // Thread 1: POS(14) + heights + feet + (optional skills) + (full or fast-4 DAG), sampled to m rows & dropped!
            let h_dag = s.spawn(move || {
                let pcols = self.dec_all_pos();
                let heights = self.dec_heights(Some(&pcols));
                let (lfoot, rfoot) = self.dec_feet();

                let heights_m: Vec<u16> = idxs.iter().map(|&i| heights[i as usize]).collect();
                let lfoot_m: Vec<u8> = idxs.iter().map(|&i| lfoot[i as usize]).collect();
                let rfoot_m: Vec<u8> = idxs.iter().map(|&i| rfoot[i as usize]).collect();
                let mut pcols_m = vec![[0u8; 14]; m];
                for (j, &idx) in idxs.iter().enumerate() {
                    let iu = idx as usize;
                    for k in 0..14 {
                        pcols_m[j][k] = pcols[k][iu];
                    }
                }
                let skills_m: Vec<Option<Vec<u8>>> = if need_skills {
                    let sk = self.dec_skills_all(Some(flags_r), Some(cas_r), Some(&pcols));
                    idxs.iter().map(|&i| sk[i as usize].clone()).collect()
                } else {
                    vec![None; m]
                };

                let mut mask = vec![false; n_targets];
                if need_full_dag {
                    mask.fill(true);
                } else {
                    for &ti in &[crate::stats::IDX_PACE, crate::stats::IDX_ACC, crate::stats::IDX_STA, crate::stats::IDX_JMP] {
                        if ti < n_targets { mask[ti] = true; }
                    }
                }
                let dag_opt = self.dec_dag_targets(
                    &mask, Some(cas_r), Some(ages_r), Some(&heights), Some((&lfoot, &rfoot)), Some(&pcols),
                );
                let mut attrs_m = vec![[0u8; ATTR_VEC_LEN]; m];
                let mut pers_m = vec![[0u8; N_PERS]; m];
                for k in 0..ATTR_VEC_LEN {
                    if let Some(ref col) = dag_opt[k] {
                        for (j, &idx) in idxs.iter().enumerate() {
                            attrs_m[j][k] = col[idx as usize];
                        }
                    }
                }
                if need_full_dag {
                    for pi in 0..N_PERS {
                        let d_idx = pdi_r[pi];
                        if let Some(Some(ref col)) = dag_opt.get(d_idx) {
                            for (j, &idx) in idxs.iter().enumerate() {
                                pers_m[j][pi] = col[idx as usize];
                            }
                        }
                    }
                }
                (heights_m, lfoot_m, rfoot_m, pcols_m, attrs_m, pers_m, skills_m)
            });

            // Main thread (Thread 2): Stream-decode every remaining column, pick m values, drop immediately!
            let (uids_m, suids_m) = {
                let uids = self.dec_uids();
                let diffs = self.dec_save_uid_diffs();
                let um: Vec<i64> = idxs.iter().map(|&i| uids[i as usize]).collect();
                let sm: Vec<i64> = idxs.iter().map(|&i| uids[i as usize].wrapping_add(diffs[i as usize])).collect();
                (um, sm)
            };
            let names_m: Vec<Vec<u8>> = {
                let nf = self.dec_name_first();
                let nr = self.dec_name_rest();
                let nfs = split_nul(&nf);
                let nrs = split_nul(&nr);
                idxs.iter().map(|&idx| {
                    let iu = idx as usize;
                    let a = nfs.get(iu).copied().unwrap_or(b"");
                    let b = nrs.get(iu).copied().unwrap_or(b"");
                    let mut v = Vec::with_capacity(a.len() + b.len());
                    v.extend_from_slice(a);
                    v.extend_from_slice(b);
                    v
                }).collect()
            };
            let (cnames_m, cuids_m, creps_m, hgc_m) = {
                let ci_all = self.dec_club_idxs();
                let cn_raw = self.dec_dict("club_names");
                let cn_sp = split_nul(&cn_raw);
                let cu_all = self.dec_club_uids();
                let cr_all = self.dec_club_reps();
                let mut cnames = Vec::with_capacity(m);
                let mut cuids = Vec::with_capacity(m);
                let mut creps = Vec::with_capacity(m);
                for &idx in idxs {
                    let ci = ci_all[idx as usize] as usize;
                    cnames.push(cn_sp.get(ci).copied().unwrap_or(b"Free Agent").to_vec());
                    cuids.push(if ci < cu_all.len() { cu_all[ci] } else { INT64_NONE });
                    creps.push(if ci < cr_all.len() { cr_all[ci] } else { INT32_NONE });
                }
                let hgc: Vec<String> = if !self.hgc_bin {
                    let hi = unpack_idx_arr(&cm::decompress_optimal(self.col("hg_club_uids")), n);
                    let hr = self.dec_dict("hg_club_uids");
                    let hs = split_nul(&hr);
                    idxs.iter().map(|&idx| {
                        String::from_utf8_lossy(hs.get(hi[idx as usize] as usize).copied().unwrap_or(b"")).into_owned()
                    }).collect()
                } else {
                    let modes = cm::decompress_optimal(self.col("hgc_modes"));
                    let hids = self.dec_hgc_ids();
                    let ext_u = if self.hgc_ext_n > 0 {
                        unpack_delta_varint(&cm::decompress_optimal(self.col("hgc_ext_uids")), self.hgc_ext_n as usize)
                    } else { Vec::new() };
                    let nc = self.club_count as u32;
                    let none_tok = nc + self.hgc_ext_n;
                    let max_i = idxs.iter().copied().max().unwrap_or(0) as usize;
                    let mut off_map: HashMap<usize, (u8, usize)> = HashMap::with_capacity(m);
                    let mut wanted = vec![false; (max_i + 1).min(n)];
                    for &idx in idxs {
                        if (idx as usize) < wanted.len() { wanted[idx as usize] = true; }
                    }
                    let mut off_c = 0usize;
                    for i in 0..wanted.len() {
                        let md = modes.get(i).copied().unwrap_or(0);
                        let cnt = if md >= 2 { (md - 1) as usize } else { 0 };
                        if wanted[i] { off_map.insert(i, (md, off_c)); }
                        off_c += cnt;
                    }
                    idxs.iter().map(|&idx| {
                        let iu = idx as usize;
                        let (md, o) = off_map.get(&iu).copied().unwrap_or((0, 0));
                        if md == 0 {
                            String::new()
                        } else if md == 1 {
                            let ci = ci_all[iu] as usize;
                            let cu = if ci < cu_all.len() { cu_all[ci] } else { INT64_NONE };
                            if cu == INT64_NONE { String::new() } else { cu.to_string() }
                        } else {
                            let cnt = (md - 1) as usize;
                            let mut st_s = String::new();
                            for k in 0..cnt {
                                if k > 0 { st_s.push(','); }
                                let cid = hids.get(o + k).copied().unwrap_or(none_tok);
                                if cid == none_tok { st_s.push_str("None"); }
                                else if (cid as usize) < cu_all.len() { st_s.push_str(&cu_all[cid as usize].to_string()); }
                                else if cid >= nc && ((cid - nc) as usize) < ext_u.len() { st_s.push_str(&ext_u[(cid - nc) as usize].to_string()); }
                                else { st_s.push_str("None"); }
                            }
                            st_s
                        }
                    }).collect()
                };
                (cnames, cuids, creps, hgc)
            };
            let (nat_m, hgn_m) = {
                let nat_all = self.dec_nation_idxs();
                let nat_raw = self.dec_dict("nation_ids");
                let nat_sp = split_nul(&nat_raw);
                let hgn_all = unpack_idx_arr(&cm::decompress_optimal(self.col("hg_nation_ids")), n);
                let hgn_raw = self.dec_dict("hg_nation_ids");
                let hgn_sp = split_nul(&hgn_raw);
                let mut nm = Vec::with_capacity(m);
                let mut hm = Vec::with_capacity(m);
                for &idx in idxs {
                    let iu = idx as usize;
                    let ns = nat_sp.get(nat_all[iu] as usize).copied().unwrap_or(b"");
                    nm.push(ns.to_vec());
                    let hr = hgn_sp.get(hgn_all[iu] as usize).copied().unwrap_or(b"");
                    let hs: &[u8] = if hr == b"=" && !ns.is_empty() {
                        match ns.iter().position(|&b| b == b',') { Some(cp) => &ns[..cp], None => ns }
                    } else { hr };
                    hm.push(hs.to_vec());
                }
                (nm, hm)
            };
            let vals_m: Vec<i64> = { let v = self.dec_value_num(Some(cas_r)); idxs.iter().map(|&i| v[i as usize]).collect() };
            let wwk_m: Vec<i64> = { let v = self.dec_wage_wk_num(Some(cas_r), Some(flags_r)); idxs.iter().map(|&i| v[i as usize]).collect() };
            let cends_m: Vec<u16> = { let v = self.dec_u16("contract_end"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let sq_m: Vec<Vec<u8>> = {
                let sq_all = unpack_idx_arr(&cm::decompress_optimal(self.col("squad_status")), n);
                let sq_raw = self.dec_dict("squad_status");
                let sq_sp = split_nul(&sq_raw);
                idxs.iter().map(|&i| sq_sp.get(sq_all[i as usize] as usize).copied().unwrap_or(b"").to_vec()).collect()
            };
            let caps_m: Vec<u16> = { let v = self.dec_u16("caps"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let (apps_m, goals_m, assists_m): (Vec<u16>, Vec<u16>, Vec<u16>) = {
                let ap = self.dec_u16("apps");
                let g = self.dec_goals_or_assists("goals", Some(&ap));
                let a = self.dec_goals_or_assists("assists", Some(&ap));
                (
                    idxs.iter().map(|&i| ap[i as usize]).collect(),
                    idxs.iter().map(|&i| g[i as usize]).collect(),
                    idxs.iter().map(|&i| a[i as usize]).collect(),
                )
            };
            let pcs_m: Vec<i16> = { let v = self.dec_i16("pc_raw"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let (rc_m, rh_m, rw_m, rb_m): (Vec<i32>, Vec<i32>, Vec<i32>, Vec<i16>) = {
                let (rc, rc_q) = self.dec_rep_current(Some(cas_r), Some(ages_r));
                let rh = self.dec_rep_home(Some(&rc_q));
                let rw = self.dec_rep_world(Some(&rc_q));
                let rb = self.dec_rep_bucket(Some(cas_r));
                (
                    idxs.iter().map(|&i| rc[i as usize]).collect(),
                    idxs.iter().map(|&i| rh[i as usize]).collect(),
                    idxs.iter().map(|&i| rw[i as usize]).collect(),
                    idxs.iter().map(|&i| rb[i as usize]).collect(),
                )
            };
            let pas_m: Vec<i16> = { let v = self.dec_pa(Some(cas_r), Some(ages_r)); idxs.iter().map(|&i| v[i as usize]).collect() };
            let lp_m: Vec<i64> = { let v = self.dec_loan_parent(Some(flags_r)); idxs.iter().map(|&i| v[i as usize]).collect() };
            let (rcn_m, rci_m) = {
                let rcn = self.dec_rc_num(Some(flags_r));
                let rcn_m: Vec<i64> = idxs.iter().map(|&i| rcn[i as usize]).collect();
                let rci: Vec<String> = if self.rci_n == 0 {
                    vec![String::new(); m]
                } else {
                    let rci_has = cm::decompress_optimal(self.col("rci_has"));
                    let max_i = idxs.iter().copied().max().unwrap_or(0) as usize;
                    let mut wanted = vec![false; (max_i + 1).min(n)];
                    for &idx in idxs { if (idx as usize) < wanted.len() { wanted[idx as usize] = true; } }
                    let mut slot_map: HashMap<usize, usize> = HashMap::new();
                    let mut sp_i = 0usize;
                    for i in 0..wanted.len() {
                        if rci_has.get(i).copied().unwrap_or(0) != 0 {
                            if wanted[i] { slot_map.insert(i, sp_i); }
                            sp_i += 1;
                        }
                    }
                    if slot_map.is_empty() {
                        vec![String::new(); m]
                    } else {
                        let t_idxs = unpack_idx_arr(&cm::decompress_optimal(self.col("rc_info")), self.rci_n as usize);
                        let t_raw = self.dec_dict("rc_info");
                        let t_sp = split_nul(&t_raw);
                        idxs.iter().enumerate().map(|(j, &idx)| {
                            let iu = idx as usize;
                            if let Some(&slot) = slot_map.get(&iu) {
                                let t_id = t_idxs.get(slot).copied().unwrap_or(u32::MAX) as usize;
                                let raw_s = t_sp.get(t_id).copied().unwrap_or(b"");
                                let s = String::from_utf8_lossy(raw_s).into_owned();
                                if (flags_r[iu] & FLAG_RC_NONE) == 0 && s.contains("=$") {
                                    s.replacen("=$", &format!("={}", rcn_m[j]), 1)
                                } else { s }
                            } else { String::new() }
                        }).collect()
                    }
                };
                (rcn_m, rci)
            };
            let avgr_m: Vec<i16> = { let v = self.dec_avg_rating(Some(flags_r)); idxs.iter().map(|&i| v[i as usize]).collect() };

            let dp_m: Vec<i16> = { let v = self.dec_derived_i16("dev_pct"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let gdp_m: Vec<i16> = { let v = self.dec_derived_i16("ga_dev_pct"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let pca_m: Vec<i16> = { let v = self.dec_derived_i16("proj_ca"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let roles_raw = if !self.derived_roles_nul.is_empty() {
                cm::decompress_optimal(&self.derived_roles_nul)
            } else { Vec::new() };
            let roles_sp = split_nul(&roles_raw);
            let pick_role_m = |k: &str| -> Vec<Vec<u8>> {
                match self.derived_cols.get(k) {
                    Some(b) if !b.is_empty() && !roles_sp.is_empty() => {
                        let arr = unpack_idx_arr(&cm::decompress_optimal(b), n);
                        idxs.iter().map(|&i| roles_sp.get(arr[i as usize] as usize).copied().unwrap_or(b"").to_vec()).collect()
                    }
                    _ => vec![Vec::new(); m],
                }
            };
            let bip_r_m = pick_role_m("best_ip_role");
            let bip_s_m: Vec<i16> = { let v = self.dec_derived_i16("best_ip_score"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let boop_r_m = pick_role_m("best_oop_role");
            let boop_s_m: Vec<i16> = { let v = self.dec_derived_i16("best_oop_score"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let pip_r_m = pick_role_m("pure_ip_role");
            let pip_s_m: Vec<i16> = { let v = self.dec_derived_i16("pure_ip_score"); idxs.iter().map(|&i| v[i as usize]).collect() };
            let poop_r_m = pick_role_m("pure_oop_role");
            let poop_s_m: Vec<i16> = { let v = self.dec_derived_i16("pure_oop_score"); idxs.iter().map(|&i| v[i as usize]).collect() };

            (
                h_dag.join().unwrap(),
                (
                    uids_m, suids_m, names_m, cnames_m, cuids_m, creps_m, nat_m, hgn_m, hgc_m,
                    vals_m, wwk_m, cends_m, sq_m, caps_m, apps_m, goals_m, assists_m, pcs_m,
                    rc_m, rh_m, rw_m, rb_m, pas_m, lp_m, rcn_m, avgr_m, rci_m,
                    dp_m, gdp_m, pca_m, bip_r_m, bip_s_m, boop_r_m, boop_s_m, pip_r_m, pip_s_m, poop_r_m, poop_s_m,
                ),
            )
        });

        let mut out = Vec::with_capacity(m * 320 + 16);
        out.extend_from_slice(&(m as u32).to_le_bytes());
        let write_bytes = |dst: &mut Vec<u8>, b: &[u8]| {
            let l = b.len().min(u16::MAX as usize);
            dst.extend_from_slice(&(l as u16).to_le_bytes());
            dst.extend_from_slice(&b[..l]);
        };
        for (j, &idx_u32) in idxs.iter().enumerate() {
            out.extend_from_slice(&(idx_u32 + 1).to_le_bytes());
            out.extend_from_slice(&uids_m[j].to_le_bytes());
            out.extend_from_slice(&suids_m[j].to_le_bytes());
            out.extend_from_slice(&cuids_m[j].to_le_bytes());
            out.extend_from_slice(&lp_m[j].to_le_bytes());
            out.extend_from_slice(&vals_m[j].to_le_bytes());
            out.extend_from_slice(&rcn_m[j].to_le_bytes());
            out.extend_from_slice(&wwk_m[j].to_le_bytes());

            out.extend_from_slice(&creps_m[j].to_le_bytes());
            out.extend_from_slice(&rc_m[j].to_le_bytes());
            out.extend_from_slice(&rh_m[j].to_le_bytes());
            out.extend_from_slice(&rw_m[j].to_le_bytes());

            out.extend_from_slice(&bdates_m[j].to_le_bytes());
            out.extend_from_slice(&cends_m[j].to_le_bytes());
            out.extend_from_slice(&heights_m[j].to_le_bytes());
            out.extend_from_slice(&caps_m[j].to_le_bytes());
            out.extend_from_slice(&apps_m[j].to_le_bytes());
            out.extend_from_slice(&goals_m[j].to_le_bytes());
            out.extend_from_slice(&assists_m[j].to_le_bytes());
            out.extend_from_slice(&cas_m[j].to_le_bytes());

            out.extend_from_slice(&avgr_m[j].to_le_bytes());
            out.extend_from_slice(&pas_m[j].to_le_bytes());
            out.extend_from_slice(&pcs_m[j].to_le_bytes());
            out.extend_from_slice(&dp_m[j].to_le_bytes());
            out.extend_from_slice(&gdp_m[j].to_le_bytes());
            out.extend_from_slice(&pca_m[j].to_le_bytes());
            out.extend_from_slice(&bip_s_m[j].to_le_bytes());
            out.extend_from_slice(&boop_s_m[j].to_le_bytes());
            out.extend_from_slice(&pip_s_m[j].to_le_bytes());
            out.extend_from_slice(&poop_s_m[j].to_le_bytes());
            out.extend_from_slice(&rb_m[j].to_le_bytes());

            out.push(flags_m[j]);
            out.push(ages_m[j]);
            out.push(lfoot_m[j]);
            out.push(rfoot_m[j]);
            out.extend_from_slice(&attrs_m[j]);
            out.extend_from_slice(&pcols_m[j]);
            out.extend_from_slice(&pers_m[j]);

            write_bytes(&mut out, &names_m[j]);
            write_bytes(&mut out, &cnames_m[j]);
            write_bytes(&mut out, &nat_m[j]);
            write_bytes(&mut out, &hgn_m[j]);
            write_bytes(&mut out, hgc_m[j].as_bytes());
            write_bytes(&mut out, rci_m[j].as_bytes());
            write_bytes(&mut out, &sq_m[j]);
            write_bytes(&mut out, &bip_r_m[j]);
            write_bytes(&mut out, &boop_r_m[j]);
            write_bytes(&mut out, &pip_r_m[j]);
            write_bytes(&mut out, &poop_r_m[j]);

            match &skills_m[j] {
                None => out.push(0),
                Some(sk) => {
                    out.push(1);
                    out.push(sk.len().min(255) as u8);
                    out.extend_from_slice(&sk[..sk.len().min(255)]);
                }
            }
        }
        out
    }

    fn pack_hydrated_from_pre(&self, idxs: &[u32], p: &PredecodedExport) -> Vec<u8> {
        let m = idxs.len();
        let n = self.count;

        let nf_sp = split_nul(&p.nf_raw);
        let nr_sp = split_nul(&p.nr_raw);
        let cn_sp = split_nul(&p.cn_raw);
        let nat_sp = split_nul(&p.nat_raw);
        let hgn_sp = split_nul(&p.hgn_raw);
        let sq_sp = split_nul(&p.sq_raw);
        let roles_sp = split_nul(&p.roles_raw);

        // Precompute hg_club strings ONLY for requested idxs (zero decompression!)
        let hgc_strs: Vec<String> = if !self.hgc_bin {
            let hsp = split_nul(&p.hgc_fb_raw);
            idxs.iter().map(|&idx| {
                let s = hsp.get(p.hgc_fb_idx[idx as usize] as usize).copied().unwrap_or(b"");
                String::from_utf8_lossy(s).into_owned()
            }).collect()
        } else {
            let nc = self.club_count as u32;
            let none_tok = nc + self.hgc_ext_n;
            let max_i = idxs.iter().copied().max().unwrap_or(0) as usize;
            let mut off_map: HashMap<usize, (u8, usize)> = HashMap::with_capacity(m);
            let mut wanted = vec![false; (max_i + 1).min(n)];
            for &idx in idxs {
                if (idx as usize) < wanted.len() { wanted[idx as usize] = true; }
            }
            let mut off_c = 0usize;
            for i in 0..wanted.len() {
                let md = p.hgc_modes.get(i).copied().unwrap_or(0);
                let cnt = if md >= 2 { (md - 1) as usize } else { 0 };
                if wanted[i] { off_map.insert(i, (md, off_c)); }
                off_c += cnt;
            }
            idxs.iter().map(|&idx| {
                let iu = idx as usize;
                let (md, o) = off_map.get(&iu).copied().unwrap_or((0, 0));
                if md == 0 {
                    String::new()
                } else if md == 1 {
                    let ci = p.ci_all[iu] as usize;
                    let cu = if ci < p.cu_all.len() { p.cu_all[ci] } else { INT64_NONE };
                    if cu == INT64_NONE { String::new() } else { cu.to_string() }
                } else {
                    let cnt = (md - 1) as usize;
                    let mut s = String::new();
                    for k in 0..cnt {
                        if k > 0 { s.push(','); }
                        let cid = p.hgc_ids.get(o + k).copied().unwrap_or(none_tok);
                        if cid == none_tok { s.push_str("None"); }
                        else if (cid as usize) < p.cu_all.len() { s.push_str(&p.cu_all[cid as usize].to_string()); }
                        else if cid >= nc && ((cid - nc) as usize) < p.hgc_ext_u.len() { s.push_str(&p.hgc_ext_u[(cid - nc) as usize].to_string()); }
                        else { s.push_str("None"); }
                    }
                    s
                }
            }).collect()
        };

        // Precompute rc_info strings ONLY for requested idxs (zero decompression!)
        let rci_strs: Vec<String> = if self.rci_n == 0 {
            vec![String::new(); m]
        } else {
            let max_i = idxs.iter().copied().max().unwrap_or(0) as usize;
            let mut wanted = vec![false; (max_i + 1).min(n)];
            for &idx in idxs {
                if (idx as usize) < wanted.len() { wanted[idx as usize] = true; }
            }
            let mut slot_map: HashMap<usize, usize> = HashMap::new();
            let mut sp_i = 0usize;
            for i in 0..wanted.len() {
                if p.rci_has.get(i).copied().unwrap_or(0) != 0 {
                    if wanted[i] { slot_map.insert(i, sp_i); }
                    sp_i += 1;
                }
            }
            if slot_map.is_empty() {
                vec![String::new(); m]
            } else {
                let t_sp = split_nul(&p.rci_t_raw);
                idxs.iter().map(|&idx| {
                    let iu = idx as usize;
                    if let Some(&slot) = slot_map.get(&iu) {
                        let t_id = p.rci_t_idxs.get(slot).copied().unwrap_or(u32::MAX) as usize;
                        let raw_s = t_sp.get(t_id).copied().unwrap_or(b"");
                        let s = String::from_utf8_lossy(raw_s).into_owned();
                        if (p.flags[iu] & FLAG_RC_NONE) == 0 && s.contains("=$") {
                            s.replacen("=$", &format!("={}", p.rcn_all[iu]), 1)
                        } else {
                            s
                        }
                    } else {
                        String::new()
                    }
                }).collect()
            }
        };

        // Pack all m rows cleanly into a flat binary buffer for instant Python struct unpack!
        let mut out = Vec::with_capacity(m * 320 + 16);
        out.extend_from_slice(&(m as u32).to_le_bytes());

        let write_bytes = |dst: &mut Vec<u8>, b: &[u8]| {
            let l = b.len().min(u16::MAX as usize);
            dst.extend_from_slice(&(l as u16).to_le_bytes());
            dst.extend_from_slice(&b[..l]);
        };

        // Precompute non_alias_pers lookup table (eliminates linear scan inside row loop)
        let mut pers_dag_idx = [usize::MAX; N_PERS];
        for pi in 0..N_PERS {
            let ai = self.pers_aliases[pi];
            if ai >= 0 {
                pers_dag_idx[pi] = ai as usize;
            } else if let Some(pos_p) = self.non_alias_pers.iter().position(|&x| x as usize == pi) {
                pers_dag_idx[pi] = ATTR_VEC_LEN + pos_p;
            }
        }

        let mut full_nm = Vec::with_capacity(64);
        for (j, &idx_u32) in idxs.iter().enumerate() {
            let i = idx_u32 as usize;
            let ci = p.ci_all[i] as usize;
            let cuid = if ci < p.cu_all.len() { p.cu_all[ci] } else { INT64_NONE };
            let crep = if ci < p.cr_all.len() { p.cr_all[ci] } else { INT32_NONE };

            out.extend_from_slice(&((i + 1) as u32).to_le_bytes());
            out.extend_from_slice(&p.uids[i].to_le_bytes());
            out.extend_from_slice(&p.uids[i].wrapping_add(p.diffs[i]).to_le_bytes());
            out.extend_from_slice(&cuid.to_le_bytes());
            out.extend_from_slice(&p.lp_all[i].to_le_bytes());
            out.extend_from_slice(&p.vals_all[i].to_le_bytes());
            out.extend_from_slice(&p.rcn_all[i].to_le_bytes());
            out.extend_from_slice(&p.wwk_all[i].to_le_bytes());

            out.extend_from_slice(&crep.to_le_bytes());
            out.extend_from_slice(&p.rc[i].to_le_bytes());
            out.extend_from_slice(&p.rh[i].to_le_bytes());
            out.extend_from_slice(&p.rw[i].to_le_bytes());

            out.extend_from_slice(&p.bdates[i].to_le_bytes());
            out.extend_from_slice(&p.cends_all[i].to_le_bytes());
            out.extend_from_slice(&p.heights[i].to_le_bytes());
            out.extend_from_slice(&p.caps_all[i].to_le_bytes());
            out.extend_from_slice(&p.apps_all[i].to_le_bytes());
            out.extend_from_slice(&p.goals_all[i].to_le_bytes());
            out.extend_from_slice(&p.assists_all[i].to_le_bytes());
            out.extend_from_slice(&p.cas[i].to_le_bytes());

            out.extend_from_slice(&p.avgr_all[i].to_le_bytes());
            out.extend_from_slice(&p.pas_all[i].to_le_bytes());
            out.extend_from_slice(&p.pcs_all[i].to_le_bytes());
            out.extend_from_slice(&p.dp_all[i].to_le_bytes());
            out.extend_from_slice(&p.gdp_all[i].to_le_bytes());
            out.extend_from_slice(&p.pca_all[i].to_le_bytes());
            out.extend_from_slice(&p.bip_s[i].to_le_bytes());
            out.extend_from_slice(&p.boop_s[i].to_le_bytes());
            out.extend_from_slice(&p.pip_s[i].to_le_bytes());
            out.extend_from_slice(&p.poop_s[i].to_le_bytes());
            out.extend_from_slice(&p.rb[i].to_le_bytes());

            out.push(p.flags[i]);
            out.push(p.ages_b[i]);
            out.push(p.lfoot[i]);
            out.push(p.rfoot[i]);

            for k in 0..ATTR_VEC_LEN {
                out.push(p.dag_cols.get(k).and_then(|c| c.get(i)).copied().unwrap_or(0));
            }
            for k in 0..14 {
                out.push(p.pcols.get(k).and_then(|c| c.get(i)).copied().unwrap_or(1));
            }
            for pi in 0..N_PERS {
                let d_idx = pers_dag_idx[pi];
                out.push(p.dag_cols.get(d_idx).and_then(|c| c.get(i)).copied().unwrap_or(0));
            }

            full_nm.clear();
            full_nm.extend_from_slice(nf_sp.get(i).copied().unwrap_or(b""));
            full_nm.extend_from_slice(nr_sp.get(i).copied().unwrap_or(b""));
            write_bytes(&mut out, &full_nm);

            let cname = cn_sp.get(ci).copied().unwrap_or(b"Free Agent");
            write_bytes(&mut out, cname);

            let nat_s = nat_sp.get(p.nat_all[i] as usize).copied().unwrap_or(b"");
            write_bytes(&mut out, nat_s);

            let hgn_raw_s = hgn_sp.get(p.hgn_all[i] as usize).copied().unwrap_or(b"");
            let hgn_s: &[u8] = if hgn_raw_s == b"=" && !nat_s.is_empty() {
                match nat_s.iter().position(|&b| b == b',') {
                    Some(cpos) => &nat_s[..cpos],
                    None => nat_s,
                }
            } else {
                hgn_raw_s
            };
            write_bytes(&mut out, hgn_s);
            write_bytes(&mut out, hgc_strs[j].as_bytes());
            write_bytes(&mut out, rci_strs[j].as_bytes());
            let sq_s = sq_sp.get(p.sq_all[i] as usize).copied().unwrap_or(b"");
            write_bytes(&mut out, sq_s);

            let pick_r = |r_arr: &[u32]| -> &[u8] {
                if r_arr.is_empty() || roles_sp.is_empty() { b"" }
                else { roles_sp.get(r_arr[i] as usize).copied().unwrap_or(b"") }
            };
            write_bytes(&mut out, pick_r(&p.bip_r));
            write_bytes(&mut out, pick_r(&p.boop_r));
            write_bytes(&mut out, pick_r(&p.pip_r));
            write_bytes(&mut out, pick_r(&p.poop_r));

            match &p.skills[i] {
                None => out.push(0),
                Some(sk) => {
                    out.push(1);
                    out.push(sk.len().min(255) as u8);
                    out.extend_from_slice(&sk[..sk.len().min(255)]);
                }
            }
        }
        out
    }
}
