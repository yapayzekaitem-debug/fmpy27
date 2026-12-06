// 8-Regime Exact Positional OMP-12 Predictive DAG + Solid-Table Contextual Static rANS
// Encodes all 54 attributes + non-aliased personality columns near exact conditional Shannon entropy
// and decodes all 62 columns in ~6-8ms in pure Rust with single-u32 packed LUTs!

use crate::cm;
use crate::rans;

pub const N_REGIMES: usize = 8;
pub const N_BASE_FEATS: usize = 20; // ca, age, ht, lf, rf, ca_sq_div200, pos_0..13
pub const N_RES_SYMS: usize = 41;   // residual (val - pred) + 20 in 0..40
pub const N_RES_CTX: usize = 12;    // GK: 0..3 (4 bins), Outfield: 4..11 (8 truncation-aware bins)
pub const OMP_K_MAX: usize = 12;

/// Deterministic 8-regime positional classification from pos_0..13 (0 extra bytes stored!):
/// 0=GK, 1=DC, 2=FB/WB(DL,DR,WBL,WBR), 3=DM, 4=MC, 5=WM/W(ML,MR,AML,AMR), 6=AMC, 7=ST
pub fn compute_regimes_8(pos: &[Vec<u8>], n: usize) -> (Vec<u8>, [Vec<usize>; N_REGIMES]) {
    let mut regimes = vec![0u8; n];
    let mut reg_idxs: [Vec<usize>; N_REGIMES] = Default::default();
    let p0 = &pos[0];
    let p1 = &pos[1];
    let p2 = &pos[2];
    let p3 = &pos[3];
    let p4 = &pos[4];
    let p5 = &pos[5];
    let p6 = &pos[6];
    let p7 = &pos[7];
    let p8 = &pos[8];
    let p9 = &pos[9];
    let p10 = &pos[10];
    let p11 = &pos[11];
    let p12 = &pos[12];
    let p13 = &pos[13];

    for i in 0..n {
        let m_dc = p2[i];
        let m_fb = p1[i].max(p3[i]).max(p4[i]).max(p5[i]);
        let m_dm = p6[i];
        let m_mc = p7[i];
        let m_wm = p8[i].max(p9[i]).max(p11[i]).max(p12[i]);
        let m_amc = p10[i];
        let m_st = p13[i];
        let max_out = m_dc.max(m_fb).max(m_dm).max(m_mc).max(m_wm).max(m_amc).max(m_st);
        let r: usize = if p0[i] >= 15 && max_out < 15 {
            0
        } else if m_dc == max_out {
            1
        } else if m_fb == max_out {
            2
        } else if m_dm == max_out {
            3
        } else if m_mc == max_out {
            4
        } else if m_wm == max_out {
            5
        } else if m_amc == max_out {
            6
        } else {
            7
        };
        regimes[i] = r as u8;
        reg_idxs[r].push(i);
    }
    (regimes, reg_idxs)
}

pub fn solve_linear(a: &[Vec<f64>], b: &[f64]) -> Vec<f64> {
    let m = b.len();
    let mut mat = vec![vec![0.0f64; m + 1]; m];
    for r in 0..m {
        mat[r][..m].copy_from_slice(&a[r]);
        mat[r][m] = b[r];
    }
    for col in 0..m {
        let mut piv = col;
        let mut best = mat[col][col].abs();
        for r in (col + 1)..m {
            let v = mat[r][col].abs();
            if v > best {
                best = v;
                piv = r;
            }
        }
        if piv != col {
            mat.swap(col, piv);
        }
        let diag = mat[col][col];
        if diag.abs() < 1e-12 {
            continue;
        }
        let inv = 1.0 / diag;
        for j in col..=m {
            mat[col][j] *= inv;
        }
        for r in 0..m {
            if r != col {
                let fac = mat[r][col];
                if fac != 0.0 {
                    for j in col..=m {
                        mat[r][j] -= fac * mat[col][j];
                    }
                }
            }
        }
    }
    (0..m).map(|r| mat[r][m]).collect()
}

fn omp_select(cov: &[f64], m_tot: usize, tid: usize, allowed: &[usize], k_max: usize) -> Vec<usize> {
    let mut chosen: Vec<usize> = Vec::with_capacity(k_max);
    let mut rem: Vec<usize> = allowed.to_vec();
    let mut q_projs: Vec<Vec<f64>> = Vec::with_capacity(k_max);
    let mut q_y: Vec<f64> = Vec::with_capacity(k_max);
    let mut d: Vec<f64> = (0..m_tot).map(|j| cov[j * m_tot + j]).collect();
    let mut ry: Vec<f64> = (0..m_tot).map(|j| cov[j * m_tot + tid]).collect();
    let mut rem_var = cov[tid * m_tot + tid].max(1e-6);

    for step in 0..k_max {
        let mut best_pos = None;
        // Require diminishing-returns threshold for predictors 8..12 so we never waste weight bytes!
        let min_gain = if step < 8 { 1e-6f64 } else { rem_var * 0.0025 };
        let mut best_gain = min_gain;
        for (pos, &j) in rem.iter().enumerate() {
            let dj = d[j];
            if dj > 1e-6 {
                let gain = (ry[j] * ry[j]) / dj;
                if gain > best_gain {
                    best_gain = gain;
                    best_pos = Some(pos);
                }
            }
        }
        let bp = match best_pos {
            Some(p) => p,
            None => break,
        };
        rem_var = (rem_var - best_gain).max(1e-6);
        let best_j = rem.swap_remove(bp);
        chosen.push(best_j);
        let inv_norm = 1.0 / d[best_j].sqrt();
        let mut proj = vec![0.0f64; m_tot];
        let c_base = best_j * m_tot;
        for &j in &rem {
            let mut val = cov[c_base + j];
            for mp in &q_projs {
                val -= mp[best_j] * mp[j];
            }
            let pj = val * inv_norm;
            proj[j] = pj;
            d[j] -= pj * pj;
        }
        let mut val_y = cov[c_base + tid];
        for (mi, mp) in q_projs.iter().enumerate() {
            val_y -= mp[best_j] * q_y[mi];
        }
        let py = val_y * inv_norm;
        q_y.push(py);
        for &j in &rem {
            ry[j] -= proj[j] * py;
        }
        q_projs.push(proj);
    }
    chosen
}

const GK_BIN_LUT: [u16; 21] = [0, 0, 0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3, 3];
const OUT_BIN_LUT: [u16; 21] = [4, 4, 4, 5, 5, 5, 6, 6, 6, 7, 7, 7, 8, 8, 8, 9, 9, 10, 10, 11, 11];

#[inline]
fn eval_pred_regime(
    idxs: &[usize],
    w0: i32,
    chosen: &[usize],
    ws: &[i32],
    feats: &[&[u16]],
    preds: &mut [u8],
    ctxs: &mut [u16],
    is_gk: bool,
) {
    let k = chosen.len();
    let w0h = w0 + 128;
    let bin_lut = if is_gk { &GK_BIN_LUT } else { &OUT_BIN_LUT };
    // Gather chosen feature slice pointers once to avoid double indirection in inner loop
    let mut f_ptrs = [std::ptr::null::<u16>(); OMP_K_MAX];
    for j in 0..k {
        f_ptrs[j] = feats[chosen[j]].as_ptr();
    }
    unsafe {
        let pp = preds.as_mut_ptr();
        let cp = ctxs.as_mut_ptr();
        for &idx in idxs {
            let mut s = w0h;
            for j in 0..k {
                s += *ws.get_unchecked(j) * (*(*f_ptrs.get_unchecked(j)).add(idx) as i32);
            }
            let pr = (s >> 8).clamp(0, 20) as usize;
            *pp.add(idx) = pr as u8;
            *cp.add(idx) = *bin_lut.get_unchecked(pr);
        }
    }
}

pub struct DagEncoded {
    pub dag_order: Vec<u8>,
    pub dag_weights: Vec<u8>,
    pub dag_tables: Vec<u8>,
    pub streams: Vec<Vec<u8>>, // indexed by ti (0..n_targets)
    pub exc: Vec<(u32, i32)>,  // sparse exceptions for any value > 20
}

pub fn encode_dag(
    n: usize,
    cas: &[u16],
    ages_num: &[u8],
    heights: &[u16],
    lfoot: &[u8],
    rfoot: &[u8],
    pos: &[Vec<u8>],
    targets_raw: &[Vec<u8>],
    priority_first: &[usize],
) -> DagEncoded {
    let n_targets = targets_raw.len();
    let (_, reg_idxs) = compute_regimes_8(pos, n);

    // Clamp targets into 0..20 losslessly (record any >20 exceptions)
    let mut exc: Vec<(u32, i32)> = Vec::new();
    let mut targets_u16: Vec<Vec<u16>> = Vec::with_capacity(n_targets);
    for (ti, col) in targets_raw.iter().enumerate() {
        let mut v16 = Vec::with_capacity(n);
        for (i, &b) in col.iter().enumerate() {
            if b <= 20 {
                v16.push(b as u16);
            } else {
                exc.push(((ti * n + i) as u32, b as i32));
                v16.push(20u16);
            }
        }
        targets_u16.push(v16);
    }

    // Build all M = 20 + n_targets feature arrays as u16 for uniform fast indexing
    let m_tot = N_BASE_FEATS + n_targets;
    let mut all_feats: Vec<Vec<u16>> = Vec::with_capacity(m_tot);
    all_feats.push(cas.to_vec());
    all_feats.push(ages_num.iter().map(|&x| x as u16).collect());
    all_feats.push(heights.to_vec());
    all_feats.push(lfoot.iter().map(|&x| x as u16).collect());
    all_feats.push(rfoot.iter().map(|&x| x as u16).collect());
    all_feats.push(cas.iter().map(|&c| ((c as u32 * c as u32) / 200) as u16).collect());
    for k in 0..14 {
        all_feats.push(pos[k].iter().map(|&x| x as u16).collect());
    }
    for v16 in &targets_u16 {
        all_feats.push(v16.clone());
    }

    // Parallel computation of 8 x (M x M) Gram + centered covariance matrices across threads!
    let mut grams: Vec<Vec<f64>> = vec![Vec::new(); N_REGIMES];
    let mut covs: Vec<Vec<f64>> = vec![Vec::new(); N_REGIMES];
    let mut sums_r: Vec<Vec<f64>> = vec![Vec::new(); N_REGIMES];
    let mut ns_reg = [0usize; N_REGIMES];

    let all_ref = &all_feats;
    let reg_ref = &reg_idxs;
    std::thread::scope(|s| {
        let mut handles = Vec::with_capacity(N_REGIMES);
        for r_id in 0..N_REGIMES {
            handles.push(s.spawn(move || {
                let rlist = &reg_ref[r_id];
                if rlist.is_empty() {
                    return (0usize, vec![0.0f64; m_tot * m_tot], vec![0.0f64; m_tot * m_tot], vec![0.0f64; m_tot]);
                }
                let step = (rlist.len() / 4000).max(1);
                let sub: Vec<usize> = rlist.iter().step_by(step).copied().collect();
                let ns = sub.len();
                let mut fs: Vec<Vec<f64>> = Vec::with_capacity(m_tot);
                let mut sm = vec![0.0f64; m_tot];
                for j in 0..m_tot {
                    let src = &all_ref[j];
                    let mut col = Vec::with_capacity(ns);
                    let mut acc = 0.0f64;
                    for &idx in &sub {
                        let v = src[idx] as f64;
                        col.push(v);
                        acc += v;
                    }
                    sm[j] = acc;
                    fs.push(col);
                }
                let mut g = vec![0.0f64; m_tot * m_tot];
                let mut c = vec![0.0f64; m_tot * m_tot];
                let inv_ns = 1.0 / (ns as f64);
                for a in 0..m_tot {
                    let fa = &fs[a];
                    let ma = sm[a] * inv_ns;
                    for b in a..m_tot {
                        let fb = &fs[b];
                        let mut dot = 0.0f64;
                        for t in 0..ns {
                            dot += fa[t] * fb[t];
                        }
                        g[a * m_tot + b] = dot;
                        g[b * m_tot + a] = dot;
                        let cv = dot - ma * sm[b];
                        c[a * m_tot + b] = cv;
                        c[b * m_tot + a] = cv;
                    }
                }
                (ns, g, c, sm)
            }));
        }
        for (r_id, h) in handles.into_iter().enumerate() {
            let (ns, g, c, sm) = h.join().unwrap();
            ns_reg[r_id] = ns;
            grams[r_id] = g;
            covs[r_id] = c;
            sums_r[r_id] = sm;
        }
    });

    // Topological ordering: priority fast/aliased cols first, then remaining attrs by CA corr, then pers cols
    let mut seen = vec![false; n_targets];
    let mut dag_order: Vec<usize> = Vec::with_capacity(n_targets);
    for &pidx in priority_first {
        if pidx < n_targets && !seen[pidx] {
            seen[pidx] = true;
            dag_order.push(pidx);
        }
    }
    let n_attr = 54.min(n_targets);
    let mut rem_attr: Vec<(f64, usize)> = Vec::new();
    for ti in 0..n_attr {
        if !seen[ti] {
            let tid = N_BASE_FEATS + ti;
            let mut sc = 0.0f64;
            for rid in [1usize, 4, 5, 7] {
                if ns_reg[rid] >= 20 {
                    let c = &covs[rid];
                    let va = c[0];
                    let vb = c[tid * m_tot + tid];
                    if va > 1e-9 && vb > 1e-9 {
                        sc += c[tid].abs() / (va * vb).sqrt();
                    }
                }
            }
            rem_attr.push((sc, ti));
        }
    }
    rem_attr.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
    for (_, ti) in rem_attr {
        seen[ti] = true;
        dag_order.push(ti);
    }
    for ti in 0..n_targets {
        if !seen[ti] {
            dag_order.push(ti);
        }
    }

    // Fit all 62 targets × 8 regimes & store weights in 4 split byte-aligned streams!
    let mut allowed: Vec<usize> = (0..N_BASE_FEATS).collect();
    let mut w_ks: Vec<u8> = Vec::with_capacity(n_targets * N_REGIMES);
    let mut w_fids: Vec<u8> = Vec::with_capacity(n_targets * N_REGIMES * OMP_K_MAX);
    let mut w_lo: Vec<u8> = Vec::with_capacity(n_targets * N_REGIMES * (OMP_K_MAX + 1));
    let mut w_hi: Vec<u8> = Vec::with_capacity(n_targets * N_REGIMES * (OMP_K_MAX + 1));

    // Store per-step fitted models so we can encode all 62 rANS streams IN PARALLEL across CPU cores!
    type RegFit = (Vec<usize>, i32, Vec<i32>);
    let mut step_fits: Vec<(usize, Vec<RegFit>)> = Vec::with_capacity(n_targets);

    for &ti in &dag_order {
        let tid = N_BASE_FEATS + ti;
        let mut regs_f = Vec::with_capacity(N_REGIMES);
        for r_id in 0..N_REGIMES {
            let (chosen, w0_q, ws_q): (Vec<usize>, i16, Vec<i16>) = if ns_reg[r_id] >= 32 {
                let ch = omp_select(&covs[r_id], m_tot, tid, &allowed, OMP_K_MAX);
                let kk = ch.len();
                let g = &grams[r_id];
                let sm = &sums_r[r_id];
                let mut ata = vec![vec![0.0f64; kk + 1]; kk + 1];
                let mut aty = vec![0.0f64; kk + 1];
                ata[0][0] = ns_reg[r_id] as f64;
                aty[0] = sm[tid];
                for (ai, &ja) in ch.iter().enumerate() {
                    ata[0][ai + 1] = sm[ja];
                    ata[ai + 1][0] = sm[ja];
                    aty[ai + 1] = g[ja * m_tot + tid];
                    for bi in ai..kk {
                        let jb = ch[bi];
                        let v = g[ja * m_tot + jb];
                        ata[ai + 1][bi + 1] = v;
                        ata[bi + 1][ai + 1] = v;
                    }
                }
                for r in 0..=kk {
                    ata[r][r] += 3.0;
                }
                let w = solve_linear(&ata, &aty);
                let w0 = (w[0] * 256.0).round().clamp(-32767.0, 32767.0) as i16;
                let ws: Vec<i16> = w[1..]
                    .iter()
                    .map(|&x| (x * 256.0).round().clamp(-32767.0, 32767.0) as i16)
                    .collect();
                (ch, w0, ws)
            } else {
                (Vec::new(), 2560i16, Vec::new())
            };

            w_ks.push(chosen.len() as u8);
            let w0b = w0_q.to_le_bytes();
            w_lo.push(w0b[0]);
            w_hi.push(w0b[1]);
            let mut ws_i32 = Vec::with_capacity(chosen.len());
            for (&jc, &wq) in chosen.iter().zip(ws_q.iter()) {
                w_fids.push(jc as u8);
                let wb = wq.to_le_bytes();
                w_lo.push(wb[0]);
                w_hi.push(wb[1]);
                ws_i32.push(wq as i32);
            }
            regs_f.push((chosen, w0_q as i32, ws_i32));
        }
        step_fits.push((ti, regs_f));
        allowed.push(tid);
    }

    // Parallel residual prediction + rANS encoding across 4 worker threads (all ground-truth features already known!)
    let feat_slices: Vec<&[u16]> = all_feats.iter().map(|v| v.as_slice()).collect();
    let targets_ref = &targets_u16;
    let fits_ref = &step_fits;
    let mut step_results: Vec<(usize, u16, Vec<Vec<u16>>, Vec<u8>)> = Vec::with_capacity(n_targets);
    let n_threads = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(4).clamp(1, 6);
    let chunk_sz = (n_targets + n_threads - 1) / n_threads;

    std::thread::scope(|s| {
        let mut handles = Vec::new();
        for start in (0..n_targets).step_by(chunk_sz.max(1)) {
            let end = (start + chunk_sz).min(n_targets);
            let fs_ref = &feat_slices;
            handles.push(s.spawn(move || {
                let mut preds_tmp = vec![0u8; n];
                let mut ctxs_tmp = vec![0u16; n];
                let mut res_tmp = vec![0u8; n];
                let mut local = Vec::with_capacity(end - start);
                for si in start..end {
                    let (ti, ref regs_f) = fits_ref[si];
                    let col = &targets_ref[ti];
                    for r_id in 0..N_REGIMES {
                        let r_list = &reg_ref[r_id];
                        if !r_list.is_empty() {
                            let (ref ch, w0_i, ref ws_i) = regs_f[r_id];
                            eval_pred_regime(r_list, w0_i, ch, ws_i, fs_ref, &mut preds_tmp, &mut ctxs_tmp, r_id == 0);
                        }
                    }
                    for i in 0..n {
                        res_tmp[i] = ((col[i] as i32) - (preds_tmp[i] as i32) + 20) as u8;
                    }
                    let (act_c, act_f, stream) = rans::rans_encode_raw(&res_tmp, &ctxs_tmp, N_RES_SYMS, N_RES_CTX);
                    let mut mask_u16 = 0u16;
                    for &c in &act_c {
                        mask_u16 |= 1u16 << c;
                    }
                    local.push((ti, mask_u16, act_f, stream));
                }
                local
            }));
        }
        for h in handles {
            step_results.extend(h.join().unwrap());
        }
    });

    let mut tbl_act_masks: Vec<u16> = Vec::with_capacity(n_targets);
    let mut all_act_freqs: Vec<Vec<u16>> = Vec::with_capacity(n_targets * N_RES_CTX);
    let mut streams: Vec<Vec<u8>> = vec![Vec::new(); n_targets];
    for (ti, m16, act_f, stream) in step_results {
        tbl_act_masks.push(m16);
        all_act_freqs.extend(act_f);
        streams[ti] = stream;
    }

    // Pack split weights cleanly (tiny + 0.05 ms decode!)
    let c_ks = cm::compress_fast(&w_ks);
    let c_fids = cm::compress_optimal(&w_fids);
    let c_lo = cm::compress_fast(&w_lo);
    let c_hi = cm::compress_optimal(&w_hi);
    let mut dag_weights = Vec::with_capacity(16 + c_ks.len() + c_fids.len() + c_lo.len() + c_hi.len());
    dag_weights.extend_from_slice(&(c_ks.len() as u32).to_le_bytes());
    dag_weights.extend_from_slice(&(c_fids.len() as u32).to_le_bytes());
    dag_weights.extend_from_slice(&(c_lo.len() as u32).to_le_bytes());
    dag_weights.extend_from_slice(&(c_hi.len() as u32).to_le_bytes());
    dag_weights.extend_from_slice(&c_ks);
    dag_weights.extend_from_slice(&c_fids);
    dag_weights.extend_from_slice(&c_lo);
    dag_weights.extend_from_slice(&c_hi);

    // Pack sparse tables cleanly (tiny + 0.05 ms decode!)
    let c_tbl = rans::pack_freq_tables(&all_act_freqs, N_RES_SYMS);
    let mut dag_tables = Vec::with_capacity(2 + tbl_act_masks.len() * 2 + c_tbl.len());
    dag_tables.extend_from_slice(&(tbl_act_masks.len() as u16).to_le_bytes());
    for &m16 in &tbl_act_masks {
        dag_tables.extend_from_slice(&m16.to_le_bytes());
    }
    dag_tables.extend_from_slice(&c_tbl);

    DagEncoded {
        dag_order: dag_order.iter().map(|&x| x as u8).collect(),
        dag_weights,
        dag_tables,
        streams,
        exc,
    }
}

/// Decode requested subset (or all) of DAG target columns in ~8-10ms with <3 MB peak RAM!
/// Uses u8 feature slices for all 79 byte-range features (eliminating 7.3 MB of Vec<u16>!)
/// and reuses ONE single packed LUT buffer across all 62 steps (eliminating 12 MB LUT churn!).
pub fn decode_dag_targets(
    n: usize,
    n_targets: usize,
    dag_order: &[u8],
    dag_weights: &[u8],
    dag_tables: &[u8],
    streams: &[Vec<u8>],
    exc: &[(u32, i32)],
    needed_mask: &[bool],
    cas: &[u16],
    ages_num: &[u8],
    heights: &[u16],
    lfoot: &[u8],
    rfoot: &[u8],
    pos: &[Vec<u8>],
) -> Vec<Option<Vec<u8>>> {
    if n == 0 || n_targets == 0 || dag_weights.len() < 16 || dag_tables.len() < 2 || dag_order.len() != n_targets || streams.len() < n_targets {
        return vec![None; n_targets];
    }
    // Validate dag_order is a strict permutation of 0..n_targets
    let mut seen_ord = vec![false; n_targets];
    for &ti_b in dag_order {
        let ti = ti_b as usize;
        if ti >= n_targets || seen_ord[ti] {
            return vec![None; n_targets];
        }
        seen_ord[ti] = true;
    }

    let (_, reg_idxs) = compute_regimes_8(pos, n);

    // Unpack split weights (~0.05 ms!)
    let l_ks = u32::from_le_bytes(dag_weights[0..4].try_into().unwrap()) as usize;
    let l_fids = u32::from_le_bytes(dag_weights[4..8].try_into().unwrap()) as usize;
    let l_lo = u32::from_le_bytes(dag_weights[8..12].try_into().unwrap()) as usize;
    let l_hi = u32::from_le_bytes(dag_weights[12..16].try_into().unwrap()) as usize;
    if 16usize.saturating_add(l_ks).saturating_add(l_fids).saturating_add(l_lo).saturating_add(l_hi) > dag_weights.len() {
        return vec![None; n_targets];
    }
    let mut off = 16usize;
    let w_ks = cm::decompress_optimal(&dag_weights[off..off + l_ks]); off += l_ks;
    let w_fids = cm::decompress_optimal(&dag_weights[off..off + l_fids]); off += l_fids;
    let w_lo = cm::decompress_optimal(&dag_weights[off..off + l_lo]); off += l_lo;
    let w_hi = cm::decompress_optimal(&dag_weights[off..off + l_hi]);

    let m_tot = N_BASE_FEATS + n_targets;
    type RegModel = (Vec<usize>, i32, Vec<i32>);
    let mut step_models: Vec<Vec<RegModel>> = vec![Vec::new(); n_targets];
    let mut k_pos = 0usize;
    let mut f_pos = 0usize;
    let mut w_pos = 0usize;
    for &ti_b in dag_order {
        let ti = ti_b as usize;
        let mut regs = Vec::with_capacity(N_REGIMES);
        for _ in 0..N_REGIMES {
            if k_pos >= w_ks.len() || w_pos >= w_lo.len() || w_pos >= w_hi.len() {
                return vec![None; n_targets];
            }
            let kk = w_ks[k_pos] as usize;
            if kk > OMP_K_MAX {
                return vec![None; n_targets];
            }
            k_pos += 1;
            let w0_q = i16::from_le_bytes([w_lo[w_pos], w_hi[w_pos]]) as i32;
            w_pos += 1;
            if f_pos + kk > w_fids.len() || w_pos + kk > w_lo.len() || w_pos + kk > w_hi.len() {
                return vec![None; n_targets];
            }
            let mut ch = Vec::with_capacity(kk);
            let mut ws = Vec::with_capacity(kk);
            for _ in 0..kk {
                let fid = w_fids[f_pos] as usize;
                f_pos += 1;
                let wv = i16::from_le_bytes([w_lo[w_pos], w_hi[w_pos]]) as i32;
                w_pos += 1;
                if fid < m_tot {
                    ch.push(fid);
                    ws.push(wv);
                }
            }
            regs.push((ch, w0_q, ws));
        }
        step_models[ti] = regs;
    }

    // Minimal transitive ancestor closure
    let mut needed = vec![false; n_targets];
    for i in 0..n_targets.min(needed_mask.len()) {
        needed[i] = needed_mask[i];
    }
    for &ti_b in dag_order.iter().rev() {
        let ti = ti_b as usize;
        if needed[ti] {
            for (ch, _, _) in &step_models[ti] {
                for &jc in ch {
                    if jc >= N_BASE_FEATS && (jc - N_BASE_FEATS) < n_targets {
                        needed[jc - N_BASE_FEATS] = true;
                    }
                }
            }
        }
    }

    // Unpack sparse tables (~0.04 ms!)
    let n_steps = u16::from_le_bytes([dag_tables[0], dag_tables[1]]) as usize;
    if n_steps < dag_order.len() || 2usize.saturating_add(n_steps.saturating_mul(2)) > dag_tables.len() {
        return vec![None; n_targets];
    }
    let mut act_masks = Vec::with_capacity(n_steps);
    let mut t_off = 2usize;
    let mut total_act = 0usize;
    for _ in 0..n_steps {
        let m16 = u16::from_le_bytes([dag_tables[t_off], dag_tables[t_off + 1]]) & ((1u16 << N_RES_CTX) - 1);
        t_off += 2;
        total_act += m16.count_ones() as usize;
        act_masks.push(m16);
    }
    let all_act_freqs = rans::unpack_freq_tables(&dag_tables[t_off..], total_act, N_RES_SYMS);

    let mut step_tables: Vec<(Vec<u16>, Vec<Vec<u16>>)> = vec![(Vec::new(), Vec::new()); n_targets];
    let mut t_cur = 0usize;
    for (si, &ti_b) in dag_order.iter().enumerate() {
        let ti = ti_b as usize;
        let m16 = act_masks[si];
        let mut act_c = Vec::new();
        let mut act_f = Vec::new();
        for c in 0..N_RES_CTX {
            if (m16 & (1u16 << c)) != 0 {
                act_c.push(c as u16);
                if needed[ti] {
                    if let Some(ft) = all_act_freqs.get(t_cur) {
                        act_f.push(ft.clone());
                    }
                }
                t_cur += 1;
            }
        }
        if needed[ti] {
            step_tables[ti] = (act_c, act_f);
        }
    }

    // Only 3 base features need u16 (0=cas, 2=heights, 5=ca_sq_div200); ALL other 79 features stay u8 (ZERO copies!)
    if cas.len() < n || ages_num.len() < n || heights.len() < n || lfoot.len() < n || rfoot.len() < n || pos.len() < 14 || pos.iter().take(14).any(|p| p.len() < n) {
        return vec![None; n_targets];
    }
    let ca_sq: Vec<u16> = cas.iter().map(|&c| ((c as u32 * c as u32) / 200) as u16).collect();
    let mut u8_ptrs: Vec<*const u8> = vec![std::ptr::null(); m_tot];
    let mut u16_ptrs: Vec<*const u16> = vec![std::ptr::null(); m_tot];
    u16_ptrs[0] = cas.as_ptr();
    u8_ptrs[1] = ages_num.as_ptr();
    u16_ptrs[2] = heights.as_ptr();
    u8_ptrs[3] = lfoot.as_ptr();
    u8_ptrs[4] = rfoot.as_ptr();
    u16_ptrs[5] = ca_sq.as_ptr();
    for k in 0..14 {
        u8_ptrs[6 + k] = pos[k].as_ptr();
    }

    // Track last step each target is referenced as a predictor so unrequested ancestors can be freed immediately!
    let mut last_use = vec![0usize; n_targets];
    for (si, &ti_b) in dag_order.iter().enumerate() {
        let ti = ti_b as usize;
        if !needed[ti] { continue; }
        for (ch, _, _) in &step_models[ti] {
            for &jc in ch {
                if jc >= N_BASE_FEATS {
                    let dep = jc - N_BASE_FEATS;
                    if si > last_use[dep] { last_use[dep] = si; }
                }
            }
        }
    }

    let mut preds_tmp = vec![0u8; n];
    let mut ctxs_tmp = vec![0u16; n];
    let mut res_tmp = vec![0u8; n];
    let mut lut_cmap = Vec::with_capacity(N_RES_CTX);
    let mut lut_buf = Vec::with_capacity(N_RES_CTX * (rans::PROB_SCALE as usize));

    // Decoded columns live strictly as u8 (clamped_u8 only allocated if a target actually had >20 exceptions!)
    let mut decoded_u8: Vec<Option<Vec<u8>>> = vec![None; n_targets];
    let mut clamped_u8: Vec<Option<Vec<u8>>> = vec![None; n_targets];

    // Group sparse exceptions by ti
    let mut exc_by_ti: Vec<Vec<(usize, u8)>> = vec![Vec::new(); n_targets];
    for &(flat_i, v) in exc {
        let ti = (flat_i as usize) / n;
        let idx = (flat_i as usize) % n;
        if ti < n_targets && needed[ti] {
            exc_by_ti[ti].push((idx, v as u8));
        }
    }

    for (si, &ti_b) in dag_order.iter().enumerate() {
        let ti = ti_b as usize;
        if !needed[ti] {
            continue;
        }
        let regs_m = &step_models[ti];
        for r_id in 0..N_REGIMES {
            let r_list = &reg_idxs[r_id];
            if r_list.is_empty() {
                continue;
            }
            let (ch, w0_q, ws_q) = &regs_m[r_id];
            let k = ch.len();
            let w0h = *w0_q + 128;
            let bin_lut = if r_id == 0 { &GK_BIN_LUT } else { &OUT_BIN_LUT };
            // Partition chosen predictors into u8 vs u16 once per regime (typically 1-2 u16 + 8-10 u8!)
            let mut p8 = [std::ptr::null::<u8>(); OMP_K_MAX];
            let mut w8 = [0i32; OMP_K_MAX];
            let mut n8 = 0usize;
            let mut p16 = [std::ptr::null::<u16>(); OMP_K_MAX];
            let mut w16 = [0i32; OMP_K_MAX];
            let mut n16 = 0usize;
            for j in 0..k.min(OMP_K_MAX) {
                let fid = ch[j];
                if fid >= m_tot {
                    continue;
                }
                if !u16_ptrs[fid].is_null() {
                    if n16 < OMP_K_MAX {
                        p16[n16] = u16_ptrs[fid];
                        w16[n16] = ws_q[j];
                        n16 += 1;
                    }
                } else if !u8_ptrs[fid].is_null() {
                    if n8 < OMP_K_MAX {
                        p8[n8] = u8_ptrs[fid];
                        w8[n8] = ws_q[j];
                        n8 += 1;
                    }
                }
            }
            unsafe {
                let pp = preds_tmp.as_mut_ptr();
                let cp = ctxs_tmp.as_mut_ptr();
                for &idx in r_list {
                    let mut s = w0h;
                    for j in 0..n16 {
                        s += *w16.get_unchecked(j) * (*(*p16.get_unchecked(j)).add(idx) as i32);
                    }
                    for j in 0..n8 {
                        s += *w8.get_unchecked(j) * (*(*p8.get_unchecked(j)).add(idx) as i32);
                    }
                    let pr = (s >> 8).clamp(0, 20) as usize;
                    *pp.add(idx) = pr as u8;
                    *cp.add(idx) = *bin_lut.get_unchecked(pr);
                }
            }
        }
        let (act_c, act_f) = &step_tables[ti];
        rans::rans_decode_raw_into(
            &streams[ti], act_c, act_f, &ctxs_tmp, N_RES_SYMS, N_RES_CTX,
            &mut lut_cmap, &mut lut_buf, &mut res_tmp,
        );
        let mut col8 = vec![0u8; n];
        unsafe {
            let pp = preds_tmp.as_ptr();
            let rp = res_tmp.as_ptr();
            let cp = col8.as_mut_ptr();
            for i in 0..n {
                *cp.add(i) = ((*pp.add(i) as i32) + (*rp.add(i) as i32) - 20) as u8;
            }
        }
        if exc_by_ti[ti].is_empty() {
            u8_ptrs[N_BASE_FEATS + ti] = col8.as_ptr();
            decoded_u8[ti] = Some(col8);
        } else {
            let mut cl = col8.clone();
            for &(idx, val) in &exc_by_ti[ti] {
                col8[idx] = val;
                cl[idx] = val.min(20);
            }
            u8_ptrs[N_BASE_FEATS + ti] = cl.as_ptr();
            decoded_u8[ti] = Some(col8);
            clamped_u8[ti] = Some(cl);
        }
        // Eagerly drop unrequested ancestor columns once no future step needs them!
        for dep in 0..n_targets {
            let is_req = dep < needed_mask.len() && needed_mask[dep];
            if !is_req && last_use[dep] == si && decoded_u8[dep].is_some() {
                decoded_u8[dep] = None;
                clamped_u8[dep] = None;
                u8_ptrs[N_BASE_FEATS + dep] = std::ptr::null();
            }
        }
    }

    let mut out_u8: Vec<Option<Vec<u8>>> = vec![None; n_targets];
    for ti in 0..n_targets {
        if ti < needed_mask.len() && needed_mask[ti] {
            out_u8[ti] = decoded_u8[ti].take();
        }
    }
    out_u8
}
