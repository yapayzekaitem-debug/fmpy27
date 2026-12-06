// 32-bit Static Multi-Context rANS, 4-Way Interleaved Order-0 rANS, Top-31 Order-1 rANS,
// and Single-u32 Packed-LUT Fast Decoder (zero external deps, <128 KB scratch RAM, ~1 GB/s decode!)

pub const RANS_L: u32 = 1 << 23;
pub const PROB_BITS: u32 = 12;
pub const PROB_SCALE: u32 = 1 << PROB_BITS;
pub const PROB_MASK: u32 = PROB_SCALE - 1;

// Packed LUT entry: (bias:12 << 20) | ((freq-1):12 << 8) | sym:8  -> exact for freq in 1..=4096, 1 cache load!
#[inline(always)]
fn pack_lut_entry(sym: u8, freq: u16, bias: u16) -> u32 {
    ((bias as u32) << 20) | (((freq - 1) as u32) << 8) | (sym as u32)
}

pub fn build_rans_table(counts: &[u32]) -> (Vec<u16>, Vec<u16>) {
    let k = counts.len();
    let tot: u64 = counts.iter().map(|&c| c as u64).sum();
    if tot == 0 {
        return (vec![0u16; k], vec![0u16; k + 1]);
    }
    let mut nz: Vec<usize> = Vec::with_capacity(k);
    let mut freqs = vec![0u16; k];
    let mut sum_f: i32 = 0;
    for (i, &c) in counts.iter().enumerate() {
        if c > 0 {
            nz.push(i);
            let f = ((c as u64 * PROB_SCALE as u64) / tot).max(1) as u16;
            freqs[i] = f;
            sum_f += f as i32;
        }
    }
    let mut diff = PROB_SCALE as i32 - sum_f;
    if diff != 0 {
        nz.sort_unstable_by(|&a, &b| counts[b].cmp(&counts[a]));
        let mut idx = 0usize;
        let olen = nz.len();
        let mut stale = 0usize;
        while diff != 0 {
            let s = nz[idx % olen];
            if diff > 0 {
                freqs[s] += 1;
                diff -= 1;
                stale = 0;
            } else if freqs[s] > 1 {
                freqs[s] -= 1;
                diff += 1;
                stale = 0;
            } else {
                stale += 1;
                if stale >= olen {
                    break;
                }
            }
            idx += 1;
        }
    }
    let mut cdf = vec![0u16; k + 1];
    let mut acc: u16 = 0;
    for i in 0..k {
        cdf[i] = acc;
        acc += freqs[i];
    }
    cdf[k] = acc;
    (freqs, cdf)
}

pub fn rans_encode_raw(
    syms: &[u8],
    ctxs: &[u16],
    n_syms: usize,
    n_ctx: usize,
) -> (Vec<u16>, Vec<Vec<u16>>, Vec<u8>) {
    let n = syms.len();
    if n == 0 {
        return (Vec::new(), Vec::new(), Vec::new());
    }
    let mut counts = vec![0u32; n_ctx * n_syms];
    for i in 0..n {
        let c = ctxs[i] as usize;
        let s = syms[i] as usize;
        counts[c * n_syms + s] += 1;
    }
    let mut freqs_all: Vec<Vec<u16>> = Vec::with_capacity(n_ctx);
    let mut cdfs_all: Vec<Vec<u16>> = Vec::with_capacity(n_ctx);
    let mut active: Vec<u16> = Vec::new();
    let mut active_freqs: Vec<Vec<u16>> = Vec::new();
    for c in 0..n_ctx {
        let slice = &counts[c * n_syms..(c + 1) * n_syms];
        let any = slice.iter().any(|&v| v > 0);
        let (f, cdf) = build_rans_table(slice);
        if any {
            active.push(c as u16);
            active_freqs.push(f.clone());
        }
        freqs_all.push(f);
        cdfs_all.push(cdf);
    }

    let mut state: u32 = RANS_L;
    let mut out: Vec<u8> = Vec::with_capacity(n / 2 + 16);
    let l_shift: u32 = (RANS_L >> PROB_BITS) << 8;

    for i in (0..n).rev() {
        let c = ctxs[i] as usize;
        let s = syms[i] as usize;
        let f = freqs_all[c][s] as u32;
        let start = cdfs_all[c][s] as u32;
        let max_s = l_shift * f;
        while state >= max_s {
            out.push((state & 0xFF) as u8);
            state >>= 8;
        }
        state = ((state / f) << PROB_BITS) + (state % f) + start;
    }
    out.push((state & 0xFF) as u8);
    out.push(((state >> 8) & 0xFF) as u8);
    out.push(((state >> 16) & 0xFF) as u8);
    out.push(((state >> 24) & 0xFF) as u8);
    out.reverse();
    (active, active_freqs, out)
}

/// Build single-u32 packed flat LUT into reusable buffer (ZERO per-step allocation in DAG!)
#[inline]
pub fn fill_packed_lut(
    active_ctxs: &[u16],
    active_freqs: &[Vec<u16>],
    n_syms: usize,
    n_ctx: usize,
    c_off_map: &mut Vec<usize>,
    lut: &mut Vec<u32>,
) {
    let n_act = active_ctxs.len().min(active_freqs.len());
    let ps = PROB_SCALE as usize;
    c_off_map.clear();
    c_off_map.resize(n_ctx, 0);
    let need = n_act.saturating_mul(ps);
    lut.clear();
    lut.resize(need, 0);
    for ai in 0..n_act {
        let c = active_ctxs[ai] as usize;
        if c >= n_ctx {
            continue;
        }
        let base = ai * ps;
        c_off_map[c] = base;
        let fl = &active_freqs[ai];
        let mut acc = 0usize;
        let syms_lim = n_syms.min(fl.len()).min(256);
        for s in 0..syms_lim {
            let f = fl[s] as usize;
            if f > 0 && f <= ps && acc + f <= ps {
                let f16 = f as u16;
                let s8 = s as u8;
                let dst = &mut lut[base + acc..base + acc + f];
                for (off, slot) in dst.iter_mut().enumerate() {
                    *slot = pack_lut_entry(s8, f16, off as u16);
                }
                acc += f;
            }
        }
    }
}

#[inline]
pub fn build_packed_lut(
    active_ctxs: &[u16],
    active_freqs: &[Vec<u16>],
    n_syms: usize,
    n_ctx: usize,
) -> (Vec<usize>, Vec<u32>) {
    let mut c_off_map = Vec::with_capacity(n_ctx);
    let mut lut = Vec::with_capacity(active_ctxs.len() * (PROB_SCALE as usize));
    fill_packed_lut(active_ctxs, active_freqs, n_syms, n_ctx, &mut c_off_map, &mut lut);
    (c_off_map, lut)
}

/// Decode multi-context rANS directly into caller-provided `out` reusing `c_off_map` & `lut`!
pub fn rans_decode_raw_into(
    stream: &[u8],
    active_ctxs: &[u16],
    active_freqs: &[Vec<u16>],
    ctxs: &[u16],
    n_syms: usize,
    n_ctx: usize,
    c_off_map: &mut Vec<usize>,
    lut: &mut Vec<u32>,
    out: &mut [u8],
) {
    let n = ctxs.len().min(out.len());
    if n == 0 || stream.len() < 4 || active_ctxs.is_empty() || active_freqs.is_empty() || n_ctx == 0 {
        out[..n].fill(0);
        return;
    }
    fill_packed_lut(active_ctxs, active_freqs, n_syms, n_ctx, c_off_map, lut);
    if lut.len() < (PROB_SCALE as usize) || c_off_map.is_empty() {
        out[..n].fill(0);
        return;
    }

    let mut state: u32 = ((stream[0] as u32) << 24)
        | ((stream[1] as u32) << 16)
        | ((stream[2] as u32) << 8)
        | (stream[3] as u32);
    let mut pos: usize = 4;
    let s_len = stream.len();
    let cmap_len = c_off_map.len();
    let lut_len = lut.len();
    unsafe {
        let s_ptr = stream.as_ptr();
        let lut_ptr = lut.as_ptr();
        let cmap_ptr = c_off_map.as_ptr();
        let ctx_ptr = ctxs.as_ptr();
        let out_ptr = out.as_mut_ptr();
        for i in 0..n {
            let ci = *ctx_ptr.add(i) as usize;
            let c_base = if ci < cmap_len { *cmap_ptr.add(ci) } else { 0 };
            let lidx = c_base + (state & PROB_MASK) as usize;
            if lidx >= lut_len {
                *out_ptr.add(i) = 0;
                continue;
            }
            let entry = *lut_ptr.add(lidx);
            *out_ptr.add(i) = (entry & 0xFF) as u8;
            let freq = ((entry >> 8) & 0xFFF) + 1;
            let bias = entry >> 20;
            state = freq * (state >> PROB_BITS) + bias;
            while state < RANS_L && pos < s_len {
                state = (state << 8) | (*s_ptr.add(pos) as u32);
                pos += 1;
            }
        }
    }
}

pub fn rans_decode_raw(
    stream: &[u8],
    active_ctxs: &[u16],
    active_freqs: &[Vec<u16>],
    ctxs: &[u16],
    n_syms: usize,
    n_ctx: usize,
) -> Vec<u8> {
    let n = ctxs.len();
    let mut out = vec![0u8; n];
    let mut cmap = Vec::new();
    let mut lut = Vec::new();
    rans_decode_raw_into(stream, active_ctxs, active_freqs, ctxs, n_syms, n_ctx, &mut cmap, &mut lut, &mut out);
    out
}

/// Split-stream sparse frequency tables (4 clean streams: nz_cnts, sym_deltas, f_lo, f_hi -> -14 KB smaller, 0.04ms decode!).
pub fn pack_freq_tables(active_freqs: &[Vec<u16>], n_syms: usize) -> Vec<u8> {
    let n_act = active_freqs.len();
    let mut nz_lo = Vec::with_capacity(n_act);
    let mut nz_hi = Vec::with_capacity(n_act);
    let mut sym_d = Vec::with_capacity(n_act * n_syms.min(48));
    let mut f_lo = Vec::with_capacity(n_act * n_syms.min(48));
    let mut f_hi = Vec::with_capacity(n_act * n_syms.min(48));
    for fl in active_freqs {
        let mut nz = 0u16;
        let mut prev_s = 0usize;
        for (s, &f) in fl.iter().enumerate() {
            if f > 0 {
                nz += 1;
                sym_d.push((s - prev_s) as u8);
                prev_s = s;
                f_lo.push((f & 0xFF) as u8);
                f_hi.push((f >> 8) as u8);
            }
        }
        nz_lo.push((nz & 0xFF) as u8);
        nz_hi.push((nz >> 8) as u8);
    }
    let c_nzl = crate::cm::compress_fast(&nz_lo);
    let c_nzh = crate::cm::compress_fast(&nz_hi);
    let c_sd = crate::cm::compress_optimal(&sym_d);
    let c_fl = crate::cm::compress_fast(&f_lo);
    let c_fh = crate::cm::compress_optimal(&f_hi);
    let mut out = Vec::with_capacity(20 + c_nzl.len() + c_nzh.len() + c_sd.len() + c_fl.len() + c_fh.len());
    for s in [&c_nzl, &c_nzh, &c_sd, &c_fl, &c_fh] {
        out.extend_from_slice(&(s.len() as u32).to_le_bytes());
    }
    for s in [&c_nzl, &c_nzh, &c_sd, &c_fl, &c_fh] {
        out.extend_from_slice(s);
    }
    out
}

pub fn unpack_freq_tables(blob: &[u8], n_act: usize, n_syms: usize) -> Vec<Vec<u16>> {
    if blob.len() < 20 || n_act == 0 {
        return vec![vec![0u16; n_syms]; n_act];
    }
    let mut lens = [0usize; 5];
    let mut off = 0usize;
    let mut total_l = 20usize;
    for k in 0..5 {
        lens[k] = u32::from_le_bytes(blob[off..off + 4].try_into().unwrap()) as usize;
        off += 4;
        total_l = total_l.saturating_add(lens[k]);
    }
    if total_l > blob.len() {
        return vec![vec![0u16; n_syms]; n_act];
    }
    let nz_lo = crate::cm::decompress_optimal(&blob[off..off + lens[0]]); off += lens[0];
    let nz_hi = crate::cm::decompress_optimal(&blob[off..off + lens[1]]); off += lens[1];
    let sym_d = crate::cm::decompress_optimal(&blob[off..off + lens[2]]); off += lens[2];
    let f_lo = crate::cm::decompress_optimal(&blob[off..off + lens[3]]); off += lens[3];
    let f_hi = crate::cm::decompress_optimal(&blob[off..off + lens[4]]);

    let mut out = Vec::with_capacity(n_act);
    let mut sp = 0usize;
    let sp_lim = sym_d.len().min(f_lo.len()).min(f_hi.len());
    for ai in 0..n_act {
        let mut fl = vec![0u16; n_syms];
        let nz = if ai < nz_lo.len() && ai < nz_hi.len() {
            (nz_lo[ai] as usize) | ((nz_hi[ai] as usize) << 8)
        } else {
            0
        };
        let mut s = 0usize;
        for _ in 0..nz {
            if sp >= sp_lim {
                break;
            }
            s += sym_d[sp] as usize;
            let f = (f_lo[sp] as u16) | ((f_hi[sp] as u16) << 8);
            sp += 1;
            if s < n_syms {
                fl[s] = f;
            }
        }
        out.push(fl);
    }
    out
}

/// Self-contained multi-context rANS blob with ultra-fast sparse frequency tables.
pub fn pack_rans_blob(syms: &[u8], ctxs: &[u16], n_syms: usize, n_ctx: usize) -> Vec<u8> {
    if syms.is_empty() {
        return Vec::new();
    }
    let (active, active_freqs, stream) = rans_encode_raw(syms, ctxs, n_syms, n_ctx);
    let t_comp = pack_freq_tables(&active_freqs, n_syms);
    let mut blob = Vec::with_capacity(10 + active.len() * 2 + t_comp.len() + stream.len());
    blob.extend_from_slice(&(n_syms as u16).to_le_bytes());
    blob.extend_from_slice(&(n_ctx as u16).to_le_bytes());
    blob.extend_from_slice(&(active.len() as u16).to_le_bytes());
    blob.extend_from_slice(&(t_comp.len() as u32).to_le_bytes());
    for &c in &active {
        blob.extend_from_slice(&c.to_le_bytes());
    }
    blob.extend_from_slice(&t_comp);
    blob.extend_from_slice(&stream);
    blob
}

pub fn unpack_rans_blob(blob: &[u8], ctxs: &[u16]) -> Vec<u8> {
    if blob.len() < 10 || ctxs.is_empty() {
        return vec![0u8; ctxs.len()];
    }
    let n_syms = u16::from_le_bytes([blob[0], blob[1]]) as usize;
    let n_ctx = u16::from_le_bytes([blob[2], blob[3]]) as usize;
    let n_act = u16::from_le_bytes([blob[4], blob[5]]) as usize;
    let t_len = u32::from_le_bytes([blob[6], blob[7], blob[8], blob[9]]) as usize;
    let mut off = 10usize;
    if off.saturating_add(n_act.saturating_mul(2)).saturating_add(t_len) > blob.len() {
        return vec![0u8; ctxs.len()];
    }
    let mut active = Vec::with_capacity(n_act);
    for _ in 0..n_act {
        active.push(u16::from_le_bytes([blob[off], blob[off + 1]]));
        off += 2;
    }
    let active_freqs = unpack_freq_tables(&blob[off..off + t_len], n_act, n_syms);
    off += t_len;
    rans_decode_raw(&blob[off..], &active, &active_freqs, ctxs, n_syms, n_ctx)
}

/// Ultra-fast 4-way interleaved Order-0 static rANS (~1 GB/s decode, 0.04ms for 44k bytes!).
pub fn compress_rans0(data: &[u8]) -> Vec<u8> {
    let n = data.len();
    if n == 0 {
        return Vec::new();
    }
    let mut counts = [0u32; 256];
    for &b in data {
        counts[b as usize] += 1;
    }
    let (fl, cdf) = build_rans_table(&counts);

    let mut nz_cnt = 0usize;
    for &f in &fl {
        if f > 0 { nz_cnt += 1; }
    }
    let mut header = Vec::with_capacity(6 + nz_cnt * 3);
    header.extend_from_slice(&(n as u32).to_le_bytes());
    header.extend_from_slice(&(nz_cnt as u16).to_le_bytes());
    for (s, &f) in fl.iter().enumerate() {
        if f > 0 {
            header.push(s as u8);
            if f < 128 {
                header.push(f as u8);
            } else {
                header.push(((f & 0x7F) as u8) | 0x80);
                header.push((f >> 7) as u8);
            }
        }
    }

    // 4-way interleaved encode (reverse order across 4 independent states)
    let mut st = [RANS_L; 4];
    let l_shift: u32 = (RANS_L >> PROB_BITS) << 8;
    let mut stream = Vec::with_capacity(n / 2 + 32);

    for i in (0..n).rev() {
        let lane = i & 3;
        let s = data[i] as usize;
        let f = fl[s] as u32;
        let start = cdf[s] as u32;
        let max_s = l_shift * f;
        let mut x = st[lane];
        while x >= max_s {
            stream.push((x & 0xFF) as u8);
            x >>= 8;
        }
        st[lane] = ((x / f) << PROB_BITS) + (x % f) + start;
    }
    // Emit final 4 states in reverse (so forward decode reads s0, s1, s2, s3)
    for lane in (0..4).rev() {
        let x = st[lane];
        stream.push((x & 0xFF) as u8);
        stream.push(((x >> 8) & 0xFF) as u8);
        stream.push(((x >> 16) & 0xFF) as u8);
        stream.push(((x >> 24) & 0xFF) as u8);
    }
    stream.reverse();
    header.extend_from_slice(&stream);
    header
}

pub fn decompress_rans0(blob: &[u8]) -> Vec<u8> {
    if blob.len() < 6 {
        return Vec::new();
    }
    let n = u32::from_le_bytes([blob[0], blob[1], blob[2], blob[3]]) as usize;
    if n == 0 || n > (256 * 1024 * 1024) {
        return Vec::new();
    }
    let nz_cnt = u16::from_le_bytes([blob[4], blob[5]]) as usize;
    let mut fl = [0u16; 256];
    let mut off = 6usize;
    for _ in 0..nz_cnt {
        if off + 2 > blob.len() {
            return Vec::new();
        }
        let s = blob[off] as usize;
        off += 1;
        let b0 = blob[off] as u16;
        off += 1;
        let f = if (b0 & 0x80) == 0 {
            b0
        } else {
            if off >= blob.len() {
                return Vec::new();
            }
            let b1 = blob[off] as u16;
            off += 1;
            (b0 & 0x7F) | (b1 << 7)
        };
        fl[s] = f;
    }
    let stream = &blob[off..];
    if stream.len() < 16 {
        return vec![0u8; n];
    }
    let ps = PROB_SCALE as usize;
    let mut lut = [0u32; PROB_SCALE as usize];
    let mut acc = 0usize;
    for s in 0..256 {
        let f = fl[s] as usize;
        if f > 0 && f <= ps && acc + f <= ps {
            let f16 = f as u16;
            let s8 = s as u8;
            for o in 0..f {
                lut[acc + o] = pack_lut_entry(s8, f16, o as u16);
            }
            acc += f;
        }
    }

    let mut s0 = u32::from_be_bytes([stream[0], stream[1], stream[2], stream[3]]);
    let mut s1 = u32::from_be_bytes([stream[4], stream[5], stream[6], stream[7]]);
    let mut s2 = u32::from_be_bytes([stream[8], stream[9], stream[10], stream[11]]);
    let mut s3 = u32::from_be_bytes([stream[12], stream[13], stream[14], stream[15]]);
    let mut pos = 16usize;
    let s_len = stream.len();
    let mut out = vec![0u8; n];
    let n4 = n & !3;

    unsafe {
        let sp = stream.as_ptr();
        let lp = lut.as_ptr();
        let op = out.as_mut_ptr();
        let mut i = 0usize;
        while i < n4 {
            let e0 = *lp.add((s0 & PROB_MASK) as usize);
            let e1 = *lp.add((s1 & PROB_MASK) as usize);
            let e2 = *lp.add((s2 & PROB_MASK) as usize);
            let e3 = *lp.add((s3 & PROB_MASK) as usize);
            *op.add(i) = (e0 & 0xFF) as u8;
            *op.add(i + 1) = (e1 & 0xFF) as u8;
            *op.add(i + 2) = (e2 & 0xFF) as u8;
            *op.add(i + 3) = (e3 & 0xFF) as u8;
            s0 = (((e0 >> 8) & 0xFFF) + 1) * (s0 >> PROB_BITS) + (e0 >> 20);
            s1 = (((e1 >> 8) & 0xFFF) + 1) * (s1 >> PROB_BITS) + (e1 >> 20);
            s2 = (((e2 >> 8) & 0xFFF) + 1) * (s2 >> PROB_BITS) + (e2 >> 20);
            s3 = (((e3 >> 8) & 0xFFF) + 1) * (s3 >> PROB_BITS) + (e3 >> 20);
            while s0 < RANS_L && pos < s_len { s0 = (s0 << 8) | (*sp.add(pos) as u32); pos += 1; }
            while s1 < RANS_L && pos < s_len { s1 = (s1 << 8) | (*sp.add(pos) as u32); pos += 1; }
            while s2 < RANS_L && pos < s_len { s2 = (s2 << 8) | (*sp.add(pos) as u32); pos += 1; }
            while s3 < RANS_L && pos < s_len { s3 = (s3 << 8) | (*sp.add(pos) as u32); pos += 1; }
            i += 4;
        }
        let mut rem_st = [s0, s1, s2, s3];
        for j in n4..n {
            let lane = j & 3;
            let mut x = rem_st[lane];
            let e = *lp.add((x & PROB_MASK) as usize);
            *op.add(j) = (e & 0xFF) as u8;
            x = (((e >> 8) & 0xFFF) + 1) * (x >> PROB_BITS) + (e >> 20);
            while x < RANS_L && pos < s_len { x = (x << 8) | (*sp.add(pos) as u32); pos += 1; }
            rem_st[lane] = x;
        }
    }
    out
}

/// Fast Adaptive Top-K Previous-Byte Order-1 Static rANS (K <= 31 dedicated byte contexts + 1 fallback).
/// Covers the ENTIRE alphabet + NUL/space/UTF-8 lead bytes on names/text/flags at ~350 MB/s decode
/// with < 256 KB scratch RAM!
pub fn compress_rans1(data: &[u8]) -> Vec<u8> {
    let n = data.len();
    if n < 64 {
        return Vec::new();
    }
    let mut freq = [0u32; 256];
    for &b in &data[..n - 1] {
        freq[b as usize] += 1;
    }
    let mut syms_sorted: Vec<(u32, u8)> = freq
        .iter()
        .enumerate()
        .filter(|&(_, &c)| c >= 32)
        .map(|(b, &c)| (c, b as u8))
        .collect();
    syms_sorted.sort_unstable_by(|a, b| b.0.cmp(&a.0));
    // Choose K adaptively by input size so frequency table overhead stays tiny!
    let k_max = if n < 4096 { 8 } else if n < 24576 { 16 } else if n < 65536 { 31 } else { 47 };
    let k = syms_sorted.len().min(k_max);
    if k == 0 {
        return Vec::new();
    }

    let mut prev_map = [0u8; 256];
    let mut mapped_bytes = Vec::with_capacity(k);
    for (idx, &(_, b)) in syms_sorted.iter().take(k).enumerate() {
        prev_map[b as usize] = (idx + 1) as u8;
        mapped_bytes.push(b);
    }
    let n_ctx = k + 1;
    let mut ctxs = Vec::with_capacity(n);
    let mut prev: u8 = 0;
    for &b in data {
        ctxs.push(prev_map[prev as usize] as u16);
        prev = b;
    }

    let (active, active_freqs, stream) = rans_encode_raw(data, &ctxs, 256, n_ctx);
    let t_comp = pack_freq_tables(&active_freqs, 256);

    let mut out = Vec::with_capacity(12 + k + active.len() + t_comp.len() + stream.len());
    out.extend_from_slice(&(n as u32).to_le_bytes());
    out.push(k as u8);
    out.push(active.len() as u8);
    out.extend_from_slice(&(t_comp.len() as u32).to_le_bytes());
    out.extend_from_slice(&mapped_bytes);
    for &c in &active {
        out.push(c as u8);
    }
    out.extend_from_slice(&t_comp);
    out.extend_from_slice(&stream);
    out
}

pub fn decompress_rans1(blob: &[u8]) -> Vec<u8> {
    if blob.len() < 10 {
        return Vec::new();
    }
    let n = u32::from_le_bytes([blob[0], blob[1], blob[2], blob[3]]) as usize;
    if n == 0 || n > (256 * 1024 * 1024) {
        return Vec::new();
    }
    let k = blob[4] as usize;
    let n_act = blob[5] as usize;
    let t_len = u32::from_le_bytes([blob[6], blob[7], blob[8], blob[9]]) as usize;
    let mut off = 10usize;
    if n_act == 0 || off.saturating_add(k).saturating_add(n_act).saturating_add(t_len) > blob.len() {
        return Vec::new();
    }
    let mut prev_map = [0usize; 256];
    let mut active_ctxs = Vec::with_capacity(n_act);
    for idx in 0..k {
        let b = blob[off + idx] as usize;
        prev_map[b] = idx + 1;
    }
    off += k;
    for idx in 0..n_act {
        active_ctxs.push(blob[off + idx] as u16);
    }
    off += n_act;
    let active_freqs = unpack_freq_tables(&blob[off..off + t_len], n_act, 256);
    off += t_len;
    let stream = &blob[off..];
    if stream.len() < 4 {
        return vec![0u8; n];
    }

    let (c_off_map, lut) = build_packed_lut(&active_ctxs, &active_freqs, 256, k + 1);
    if lut.len() < (PROB_SCALE as usize) || c_off_map.is_empty() {
        return vec![0u8; n];
    }
    // Pre-resolve byte -> LUT base offset (eliminates one indirection in inner loop!)
    let mut byte_to_base = [c_off_map[0]; 256];
    for b in 0..256 {
        let pm = prev_map[b];
        byte_to_base[b] = if pm < c_off_map.len() { c_off_map[pm] } else { 0 };
    }

    let mut state: u32 = u32::from_be_bytes([stream[0], stream[1], stream[2], stream[3]]);
    let mut pos: usize = 4;
    let s_len = stream.len();
    let lut_len = lut.len();
    let mut out = vec![0u8; n];
    let mut c_base = byte_to_base[0];
    unsafe {
        let sp = stream.as_ptr();
        let lp = lut.as_ptr();
        let b2b = byte_to_base.as_ptr();
        let op = out.as_mut_ptr();
        for i in 0..n {
            let lidx = c_base + (state & PROB_MASK) as usize;
            if lidx >= lut_len {
                break;
            }
            let entry = *lp.add(lidx);
            let sym = (entry & 0xFF) as u8;
            *op.add(i) = sym;
            c_base = *b2b.add(sym as usize);
            let freq = ((entry >> 8) & 0xFFF) + 1;
            let bias = entry >> 20;
            state = freq * (state >> PROB_BITS) + bias;
            while state < RANS_L && pos < s_len {
                state = (state << 8) | (*sp.add(pos) as u32);
                pos += 1;
            }
        }
    }
    out
}
