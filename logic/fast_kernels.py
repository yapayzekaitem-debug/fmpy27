# language: Python 3.14, file: logic/fast_kernels.py, target: Zero-import C-builtin sub-interpreter compute kernels over contiguous SoA memoryviews
from __future__ import annotations

import math
import struct
from array import array
from collections import OrderedDict
from typing import Any

ATTR_STRIDE = 54
POS_STRIDE = 14
DEV_STRIDE = 28
_UNPACK_DEV = struct.Struct("<14h").unpack_from
_INV_SQRT2 = 1.0 / math.sqrt(2.0)
_INV_SQRT2PI = 1.0 / math.sqrt(2.0 * math.pi)
_ROLE_NONE = 65535

# Per-sub-interpreter compiled plan kernel cache (strictly bounded LRU — zero unbounded growth).
_PLAN_FN_CACHE_MAX = 256
_PLAN_FN_CACHE: OrderedDict[tuple[Any, ...], Any] = OrderedDict()


def _cache_plan_fn(spec: tuple[Any, ...], fn: Any) -> Any:
    _PLAN_FN_CACHE[spec] = fn
    _PLAN_FN_CACHE.move_to_end(spec)
    while len(_PLAN_FN_CACHE) > _PLAN_FN_CACHE_MAX:
        _PLAN_FN_CACHE.popitem(last=False)
    return fn


def _interp20(shape: tuple[float, ...], p: float) -> float:
    if p <= 0.0:
        return shape[0]
    if p >= 1.0:
        return shape[19]
    t = p * 19.0
    lo = int(t)
    if lo >= 19:
        return shape[19]
    return shape[lo] + (shape[lo + 1] - shape[lo]) * (t - lo)


def _max_pos_at(pos_buf: Any, pos_off: int, pos_mask: int) -> int:
    if pos_buf is None or not pos_mask or len(pos_buf) < pos_off + 14:
        return 0
    best = 0
    m = pos_mask
    bit = 0
    while m and bit < 14:
        if m & 1:
            v = pos_buf[pos_off + bit]
            if v > best:
                best = v
        m >>= 1
        bit += 1
    return 20 if best > 20 else best


def compile_plan_offset_eval(spec: tuple[Any, ...]) -> Any:
    """Compile a zero-branch unrolled LUT evaluator + exact sparse-zero fallback for one unique RolePlan."""
    cached = _PLAN_FN_CACHE.get(spec)
    if cached is not None:
        _PLAN_FN_CACHE.move_to_end(spec)
        return cached

    vec_items, synergies, prof_item, sport_item, wf_item, pos_fam_item, denom, min_cov = spec
    if denom <= 0.0:
        def _zero_eval(_buf: Any, _off: int, _dense: int, _pbuf: Any = None, _poff: int = 0) -> float:
            return -1.0
        return _cache_plan_fn(spec, _zero_eval)

    needs_pos = pos_fam_item is not None or any(
        t[0] == 2 for _w, _oc, terms in synergies for t in terms
    )
    ns: dict[str, Any] = {
        "vec_items": vec_items,
        "synergies": synergies,
        "prof_item": prof_item,
        "sport_item": sport_item,
        "wf_item": wf_item,
        "pos_fam_item": pos_fam_item,
        "min_cov": min_cov,
        "scale": 100.0 / denom,
        "_interp20": _interp20,
        "_max_pos_at": _max_pos_at,
    }
    terms: list[str] = []
    if not needs_pos:
        for k, (idx, _w, table) in enumerate(vec_items):
            tname = f"t{k}"
            ns[tname] = table
            terms.append(f"{tname}[b[o+{idx}]]")
        for si, (w_syn, out_curve, syn_terms) in enumerate(synergies):
            prod_parts: list[str] = []
            for ti, (kind, idx, _pm, s21) in enumerate(syn_terms):
                sname = f"s{si}_{ti}"
                ns[sname] = s21
                if kind == 0:
                    prod_parts.append(f"{sname}[b[o+{idx}]]")
                else:
                    prod_parts.append(f"{sname}[b[o+52] if b[o+52]<b[o+53] else b[o+53]]")
            p_expr = "*".join(prod_parts) if prod_parts else "1.0"
            if out_curve is not None:
                oc_name = f"oc{si}"
                ns[oc_name] = out_curve
                p_expr = f"_interp20({oc_name}, {p_expr})"
            wname = f"ws{si}"
            if w_syn >= 0.0:
                ns[wname] = w_syn
                terms.append(f"{wname}*({p_expr})")
            else:
                ns[wname] = -w_syn
                terms.append(f"{wname}*(1.0 - ({p_expr}))")
        if prof_item is not None:
            p_idx, _wp, t_p = prof_item
            ns["tp"] = t_p
            terms.append(f"tp[b[o+{p_idx}]]")
        if sport_item is not None:
            s_idx, _ws, t_s = sport_item
            ns["ts"] = t_s
            terms.append(f"ts[b[o+{s_idx}]]")
        if wf_item is not None:
            lf_idx, rf_idx, _wwf, t_wf = wf_item
            ns["twf"] = t_wf
            terms.append(f"twf[b[o+{lf_idx}] if b[o+{lf_idx}]<b[o+{rf_idx}] else b[o+{rf_idx}]]")

    fast_expr = " + ".join(terms) if terms else "0.0"
    fast_block = (
        "    if dense:\n"
        f"        val = ({fast_expr}) * scale\n"
        "        return 100.0 if val >= 100.0 else (0.0 if val <= 0.0 else val)\n"
        if not needs_pos
        else ""
    )
    src = (
        "def _eval(b, o, dense, pbuf=None, poff=0):\n"
        + fast_block
        + "    absolute = 0.0\n"
        "    known = 0.0\n"
        "    for idx, weight, table in vec_items:\n"
        "        v = b[o + idx]\n"
        "        if v:\n"
        "            absolute += table[v]\n"
        "            known += weight\n"
        "    if pos_fam_item is not None and pbuf is not None:\n"
        "        pmask, w_pf, t_pf = pos_fam_item\n"
        "        fam = _max_pos_at(pbuf, poff, pmask)\n"
        "        if fam:\n"
        "            absolute += t_pf[fam]\n"
        "            known += w_pf\n"
        "    for w_syn, out_curve, syn_terms in synergies:\n"
        "        prod = 1.0\n"
        "        ok = True\n"
        "        for kind, idx, pmask, s21 in syn_terms:\n"
        "            if kind == 0:\n"
        "                v = b[o + idx]\n"
        "            elif kind == 1:\n"
        "                lf = b[o + 52]\n"
        "                rf = b[o + 53]\n"
        "                v = (lf if lf < rf else rf) if (lf and rf) else 0\n"
        "            else:\n"
        "                v = _max_pos_at(pbuf, poff, pmask)\n"
        "            if not v:\n"
        "                ok = False\n"
        "                break\n"
        "            prod *= s21[v]\n"
        "        if ok:\n"
        "            if out_curve is not None:\n"
        "                prod = _interp20(out_curve, prod)\n"
        "            if w_syn >= 0.0:\n"
        "                absolute += w_syn * prod\n"
        "                known += w_syn\n"
        "            else:\n"
        "                aw_syn = -w_syn\n"
        "                absolute += aw_syn * (1.0 - prod)\n"
        "                known += aw_syn\n"
        "    if prof_item is not None:\n"
        "        p_idx, w_p, t_p = prof_item\n"
        "        vp = b[o + p_idx]\n"
        "        if vp:\n"
        "            absolute += t_p[vp]\n"
        "            known += w_p\n"
        "    if sport_item is not None:\n"
        "        s_idx, w_s, t_s = sport_item\n"
        "        vs = b[o + s_idx]\n"
        "        if vs:\n"
        "            absolute += t_s[vs]\n"
        "            known += w_s\n"
        "    if wf_item is not None:\n"
        "        lf_idx, rf_idx, w_wf, t_wf = wf_item\n"
        "        lf = b[o + lf_idx]\n"
        "        rf = b[o + rf_idx]\n"
        "        if lf and rf:\n"
        "            absolute += t_wf[lf if lf < rf else rf]\n"
        "            known += w_wf\n"
        "    if known <= 0.0 or known < min_cov:\n"
        "        return -1.0\n"
        "    val = (absolute / known) * 100.0\n"
        "    return 100.0 if val >= 100.0 else (0.0 if val <= 0.0 else val)\n"
    )
    exec(src, ns)
    fn = ns["_eval"]
    return _cache_plan_fn(spec, fn)


def _eval_dev_fast(
    dev_kernel: tuple[Any, ...],
    dev_buf: Any,
    dev_off: int,
    is_gk: bool,
) -> tuple[float, float, float]:
    """Evaluate (dev_pct, ga_dev_pct, proj_ca) directly from packed <14h dev_buf using compiled LUTs."""
    ca, pa_raw, _pc, age, _pk, prof, amb, _pres, det, wr, nf, inj, _cons, _imp = _UNPACK_DEV(dev_buf, dev_off)
    if age < 0:
        return -1.0, -1.0, -1.0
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
    headroom = (pa_raw - ca) if (pa_raw >= 0 and pa_raw > ca) else 0

    if is_emp:
        if headroom <= 0:
            pa_f = float(pa_raw if pa_raw >= 0 else ca)
            return 0.0, 0.0, pa_f
        p_i = 20 if prof > 20 else (1 if prof < 1 else prof)
        a_i = 20 if amb > 20 else (1 if amb < 1 else amb)
        d_i = 20 if det > 20 else (1 if det < 1 else det)
        nf_i = 20 if nf > 20 else (0 if nf < 0 else nf)

        drive = prof_lut[p_i] + amb_lut[a_i] + det_lut[d_i]
        if drive < 0.05:
            drive = 0.05
        elif drive > 1.0:
            drive = 1.0
        availability = avail_lut[nf_i]

        tbl = age_gk if is_gk else age_out
        age_idx = 64 if age > 64 else (0 if age < 0 else age)
        rem_years, age_rate, early_cap_gt15 = tbl[age_idx]

        cap_exp = ca_scale * rem_years * drive * availability
        s_term = 0.28 * cap_exp
        sigma = math.sqrt(36.0 + s_term * s_term)
        early_cap = early_cap_gt15 if headroom > 15 else 1.0
        z = (cap_exp - (headroom - 2.5)) / sigma
        ga_prob = 0.5 * (1.0 + math.erf(z * _INV_SQRT2)) * early_cap * 100.0
        if ga_prob < 0.0:
            ga_prob = 0.0
        elif ga_prob > 99.0:
            ga_prob = 99.0
        ga_dev_pct = round(ga_prob, 1)

        if gap_aware:
            dev_pct = ga_dev_pct
            gap_f = float(headroom)
            if sigma <= 1e-9:
                exp_gain = gap_f if cap_exp > gap_f else (0.0 if cap_exp < 0.0 else cap_exp)
            else:
                a = -cap_exp / sigma
                b = (gap_f - cap_exp) / sigma
                phi_a = math.exp(-0.5 * a * a) * _INV_SQRT2PI
                phi_b = math.exp(-0.5 * b * b) * _INV_SQRT2PI
                cdf_a = 0.5 * (1.0 + math.erf(a * _INV_SQRT2))
                cdf_b = 0.5 * (1.0 + math.erf(b * _INV_SQRT2))
                eg = cap_exp * (cdf_b - cdf_a) + sigma * (phi_a - phi_b) + gap_f * (1.0 - cdf_b)
                exp_gain = gap_f if eg > gap_f else (0.0 if eg < 0.0 else eg)
            pa_f = float(pa_raw if pa_raw >= 0 else ca)
            proj_ca = round(pa_f if (ca + exp_gain) > pa_f else (ca + exp_gain), 1)
        else:
            raw_ng = drive * age_rate * availability * 100.0
            if raw_ng < 0.0:
                raw_ng = 0.0
            elif raw_ng > 99.0:
                raw_ng = 99.0
            dev_pct = round(raw_ng, 1)
            pa_f = float(pa_raw if pa_raw >= 0 else ca)
            proj_val = ca + headroom * (dev_pct * 0.01)
            proj_ca = round(pa_f if proj_val > pa_f else proj_val, 1)
        return dev_pct, ga_dev_pct, proj_ca

    # Legacy mode exact parity.
    p_i = 20 if prof > 20 else (0 if prof < 0 else prof)
    a_i = 20 if amb > 20 else (0 if amb < 0 else amb)
    d_i = 20 if det > 20 else (0 if det < 0 else det)
    w_i = 20 if wr > 20 else (0 if wr < 0 else wr)
    att = prof_lut[p_i] + amb_lut[a_i] + det_lut[d_i] + wr_lut[w_i]
    if att < 0.05:
        att = 0.05
    elif att > 1.0:
        att = 1.0

    age_idx = 64 if age > 64 else (0 if age < 0 else age)
    age_fac = age_out[age_idx] if age <= 64 else post_peak
    dur = 1.0 + nf_bonus * ((nf - 10.0) * 0.1) - inj_pen * (inj * 0.05)
    if dur < 0.55:
        dur = 0.55
    elif dur > 1.10:
        dur = 1.10

    if headroom <= 0:
        dev_pct = 0.0
        ga_dev_pct = 0.0
    else:
        base = att * dur
        ceil = (base * (age_fac ** 0.35)) if age_fac > 0.0 else 0.0
        if ceil > 1.0:
            ceil = 1.0
        cap = 90.0 * age_fac * base
        ga_raw = (ceil / math.sqrt(1.0 + ((ceil * headroom) / max(1e-9, cap)) ** 2) * 100.0) if cap > 0.0 else 0.0
        if ga_raw < 0.0:
            ga_raw = 0.0
        elif ga_raw > 99.0:
            ga_raw = 99.0
        ga_dev_pct = round(ga_raw, 1)
        if gap_aware:
            dev_pct = ga_dev_pct
        else:
            lin = att * age_fac * dur * 100.0
            if lin < 0.0:
                lin = 0.0
            elif lin > 99.0:
                lin = 99.0
            dev_pct = round(lin, 1)
    if pa_raw >= 0:
        pa_f = float(pa_raw)
        proj_val = ca + headroom * (dev_pct * 0.01)
        proj_ca = round(pa_f if proj_val > pa_f else proj_val, 1)
    else:
        proj_ca = float(ca)
    return dev_pct, ga_dev_pct, proj_ca


def run_noop(_: int) -> int:
    return 1


def run_role_slice(args: tuple[Any, ...]) -> int:
    """Evaluate one unique RolePlan across [start, end) directly into writable float64 output memoryview."""
    attr_mv, pos_mv, dense_mv, out_mv, start, end, spec = args
    fn = compile_plan_offset_eval(spec)
    cnt = end - start
    local_out = array("d", [-1.0]) * cnt
    k = 0
    off = start * ATTR_STRIDE
    poff = start * POS_STRIDE
    for i in range(start, end):
        local_out[k] = fn(attr_mv, off, dense_mv[i], pos_mv, poff)
        off += ATTR_STRIDE
        poff += POS_STRIDE
        k += 1
    out_mv[start * 8 : end * 8] = local_out.tobytes()
    return cnt


def run_role_slice_bytes(args: tuple[Any, ...]) -> tuple[int, bytes]:
    """ProcessPool fallback variant returning compact float64 bytes."""
    attr_mv, pos_mv, dense_mv, start, end, spec = args
    fn = compile_plan_offset_eval(spec)
    cnt = end - start
    local_out = array("d", [-1.0]) * cnt
    k = 0
    off = start * ATTR_STRIDE
    poff = start * POS_STRIDE
    for i in range(start, end):
        local_out[k] = fn(attr_mv, off, dense_mv[i], pos_mv, poff)
        off += ATTR_STRIDE
        poff += POS_STRIDE
        k += 1
    return start, local_out.tobytes()


def run_groups_slice(args: tuple[Any, ...]) -> int:
    """
    Fused zero-copy SoA kernel for derived groups across a contiguous slice of target indices.
    Writes directly into disjoint slices of preallocated output memoryviews:
      - out_dev_mv:   3 * float64 per item (dev_pct, ga_dev_pct, proj_ca; -1.0 = None)
      - out_pos_mv:   2 * uint16 per item  (pos_bitmask_14, is_gk)
      - out_sum_mv:   8 * uint16 per item  (bip_idx, bip_sc10, boop_idx, boop_sc10, pip_idx, pip_sc10, poop_idx, poop_sc10)
    """
    (
        attr_mv,
        pos_mv,
        dev_mv,
        age_mv,
        dense_mv,
        idx_mv,
        out_dev_mv,
        out_pos_mv,
        out_sum_mv,
        slice_start,
        slice_end,
        flags,
        min_rating,
        dev_kernel,
        summary_dispatch,
    ) = args

    need_dev, need_pos, need_bip, need_boop, need_pip, need_poop = flags
    need_any_sum = need_bip or need_boop or need_pip or need_poop
    cnt = slice_end - slice_start

    # Unpack index list (uint32 array memoryview or None for dense 0..N-1 range).
    if idx_mv is not None:
        idx_arr = array("I")
        idx_arr.frombytes(idx_mv[slice_start * 4 : slice_end * 4])
    else:
        idx_arr = None

    dev_out = array("d", [-1.0]) * (cnt * 3) if need_dev else None
    pos_out = array("H", [0]) * (cnt * 2) if need_pos else None
    sum_out = array("H", [0]) * (cnt * 8) if need_any_sum else None

    if need_any_sum:
        (
            plan_specs,
            pos_nat_ip,
            pos_nat_oop,
            gk_pure_ip,
            gk_pure_oop,
            out_pure_ip,
            out_pure_oop,
        ) = summary_dispatch
        plan_fns = tuple(compile_plan_offset_eval(sp) for sp in plan_specs)
        n_plans = len(plan_fns)
    else:
        plan_fns = ()
        pos_nat_ip = pos_nat_oop = ()
        gk_pure_ip = gk_pure_oop = out_pure_ip = out_pure_oop = ()
        n_plans = 0

    for k in range(cnt):
        pi = idx_arr[k] if idx_arr is not None else (slice_start + k)
        po = pi * POS_STRIDE

        # Scan 14 position bytes once to build bitmask + gk/outfield flags.
        pos_mask = 0
        gk_r = pos_mv[po]
        has_outfield = False
        if gk_r >= min_rating:
            pos_mask = 1
        out_max_15 = 0
        for b in range(1, 14):
            rv = pos_mv[po + b]
            if rv >= min_rating:
                pos_mask |= (1 << b)
                has_outfield = True
            if rv >= 15:
                out_max_15 = 1
        gk_pos = bool(pos_mask & 1) or (pos_mask == 0 and gk_r >= 15)
        is_pure_gk = gk_pos and not has_outfield
        is_gk_dev = (gk_r >= 15) and (out_max_15 == 0)

        if pos_out is not None:
            j2 = k * 2
            pos_out[j2] = pos_mask
            pos_out[j2 + 1] = 1 if is_pure_gk else 0

        if dev_out is not None and age_mv[pi]:
            dp, gdp, pca = _eval_dev_fast(dev_kernel, dev_mv, pi * DEV_STRIDE, is_gk_dev)
            j3 = k * 3
            dev_out[j3] = dp
            dev_out[j3 + 1] = gdp
            dev_out[j3 + 2] = pca

        if sum_out is not None:
            ao = pi * ATTR_STRIDE
            dflag = dense_mv[pi]
            # Per-player cache of unique plan scores (at most 10 in strict mode, 79 in empirical).
            pcache: list[float] = [-2.0] * n_plans

            def _score_plan(pidx: int) -> float:
                v = pcache[pidx]
                if v == -2.0:
                    raw = plan_fns[pidx](attr_mv, ao, dflag, pos_mv, po)
                    v = round(raw, 2) if raw >= 0.0 else -1.0
                    pcache[pidx] = v
                return v

            j8 = k * 8
            # Natural Best IP
            if need_bip:
                best_r = _ROLE_NONE
                best_s = -1.0
                if pos_mask:
                    # Evaluate in canonical valid_roles order across playable positions.
                    seen_mask = 0
                    for b in range(14):
                        if pos_mask & (1 << b):
                            for ridx, pidx in pos_nat_ip[b]:
                                bit = 1 << ridx
                                if seen_mask & bit:
                                    continue
                                seen_mask |= bit
                                sc = _score_plan(pidx)
                                if sc >= 0.0 and (best_r == _ROLE_NONE or sc > best_s or (sc == best_s and ridx < best_r)):
                                    best_r = ridx
                                    best_s = sc
                sum_out[j8] = best_r
                sum_out[j8 + 1] = int(round(round(best_s, 1) * 10.0)) if best_r != _ROLE_NONE else 0
            else:
                sum_out[j8] = _ROLE_NONE

            # Natural Best OOP
            if need_boop:
                best_r = _ROLE_NONE
                best_s = -1.0
                if pos_mask:
                    seen_mask = 0
                    for b in range(14):
                        if pos_mask & (1 << b):
                            for ridx, pidx in pos_nat_oop[b]:
                                bit = 1 << ridx
                                if seen_mask & bit:
                                    continue
                                seen_mask |= bit
                                sc = _score_plan(pidx)
                                if sc >= 0.0 and (best_r == _ROLE_NONE or sc > best_s or (sc == best_s and ridx < best_r)):
                                    best_r = ridx
                                    best_s = sc
                sum_out[j8 + 2] = best_r
                sum_out[j8 + 3] = int(round(round(best_s, 1) * 10.0)) if best_r != _ROLE_NONE else 0
            else:
                sum_out[j8 + 2] = _ROLE_NONE

            # Pure Best IP (GK pool vs outfield pool)
            if need_pip:
                best_r = _ROLE_NONE
                best_s = -1.0
                if gk_pos:
                    for ridx, pidx in gk_pure_ip:
                        sc = _score_plan(pidx)
                        if sc >= 0.0 and (best_r == _ROLE_NONE or sc > best_s or (sc == best_s and ridx < best_r)):
                            best_r = ridx
                            best_s = sc
                if has_outfield or not gk_pos:
                    for ridx, pidx in out_pure_ip:
                        sc = _score_plan(pidx)
                        if sc >= 0.0 and (best_r == _ROLE_NONE or sc > best_s or (sc == best_s and ridx < best_r)):
                            best_r = ridx
                            best_s = sc
                sum_out[j8 + 4] = best_r
                sum_out[j8 + 5] = int(round(round(best_s, 1) * 10.0)) if best_r != _ROLE_NONE else 0
            else:
                sum_out[j8 + 4] = _ROLE_NONE

            # Pure Best OOP
            if need_poop:
                best_r = _ROLE_NONE
                best_s = -1.0
                if gk_pos:
                    for ridx, pidx in gk_pure_oop:
                        sc = _score_plan(pidx)
                        if sc >= 0.0 and (best_r == _ROLE_NONE or sc > best_s or (sc == best_s and ridx < best_r)):
                            best_r = ridx
                            best_s = sc
                if has_outfield or not gk_pos:
                    for ridx, pidx in out_pure_oop:
                        sc = _score_plan(pidx)
                        if sc >= 0.0 and (best_r == _ROLE_NONE or sc > best_s or (sc == best_s and ridx < best_r)):
                            best_r = ridx
                            best_s = sc
                sum_out[j8 + 6] = best_r
                sum_out[j8 + 7] = int(round(round(best_s, 1) * 10.0)) if best_r != _ROLE_NONE else 0
            else:
                sum_out[j8 + 6] = _ROLE_NONE

    if dev_out is not None and out_dev_mv is not None:
        out_dev_mv[slice_start * 24 : slice_end * 24] = dev_out.tobytes()
    if pos_out is not None and out_pos_mv is not None:
        out_pos_mv[slice_start * 4 : slice_end * 4] = pos_out.tobytes()
    if sum_out is not None and out_sum_mv is not None:
        out_sum_mv[slice_start * 16 : slice_end * 16] = sum_out.tobytes()
    return cnt

