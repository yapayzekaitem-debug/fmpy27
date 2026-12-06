# language: Python 3.14, file: dev.py, target: FM27 dual-mode development probability calculator
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

VALID_DEV_MODES = ("empirical", "legacy")

# Empirical outfield annual CA growth curve g(age) from CA progression data:
# fast 15-21, transition 22-23, cliff at 24, trickle 25-26, near-zero 27+.
_EMPIRICAL_AGE_WEIGHTS: tuple[tuple[int, float], ...] = (
    (15, 1.00),
    (16, 1.00),
    (17, 1.00),
    (18, 1.00),
    (19, 0.92),
    (20, 0.84),
    (21, 0.72),
    (22, 0.50),
    (23, 0.34),
    (24, 0.18),
    (25, 0.09),
    (26, 0.04),
    (27, 0.015),
    (28, 0.008),
    (29, 0.004),
)
_LEGACY_BASELINE_AGE_REF: dict[str, float] = {
    "15": 1.0,
    "16": 1.0,
    "17": 1.0,
    "18": 1.0,
    "19": 0.95,
    "20": 0.88,
    "21": 0.78,
    "22": 0.66,
    "23": 0.52,
    "24": 0.38,
    "25": 0.25,
    "26": 0.14,
    "27": 0.07,
    "28": 0.03,
}
_EMP_AGE_DICT = dict(_EMPIRICAL_AGE_WEIGHTS)
_INV_SQRT2 = 1.0 / math.sqrt(2.0)
_INV_SQRT2PI = 1.0 / math.sqrt(2.0 * math.pi)


def normalize_dev_mode(mode: Any) -> str:
    val = str(mode or "empirical").strip().lower()
    return val if val in VALID_DEV_MODES else "empirical"


@dataclass(frozen=True, slots=True)
class DevProjection:
    """Explicit, inspectable development likelihood and ceiling projection."""

    ca: int
    pa: int | None
    pa_range_code: int | None
    headroom: int
    dev_probability: float | None
    ga_dev_probability: float | None
    projected_ca: float | None
    attitude_score: float
    age_factor: float | None
    durability_factor: float
    professionalism: int
    ambition: int
    determination: int
    work_rate: int
    natural_fitness: int
    injury_proneness: int
    pressure: int
    consistency: int
    important_matches: int
    personality_known: bool


def _age_factor(age: int, dev_cfg: dict[str, Any]) -> float:
    """Legacy age lookup (preserved 100% for legacy dev_mode)."""
    if age > 64:
        return float(dev_cfg.get("post_peak_age_factor", 0.01))
    table = dev_cfg.get("age_factors", {})
    key = str(age)
    if key in table:
        return float(table[key])
    if age < 15:
        return 1.0
    return float(dev_cfg.get("post_peak_age_factor", 0.01))


def _empirical_annual_weight(eff_age: float, post_peak: float) -> float:
    if eff_age <= 18.0:
        return 1.0
    if eff_age >= 29.0:
        return max(0.0, post_peak * 0.4)
    lo = int(math.floor(eff_age))
    hi = lo + 1
    frac = eff_age - lo
    w_lo = _EMP_AGE_DICT.get(lo, post_peak)
    w_hi = _EMP_AGE_DICT.get(hi, post_peak)
    return w_lo + (w_hi - w_lo) * frac


def _is_legacy_default_age_table(table: Any) -> bool:
    """True when `table` is an untouched copy of the old legacy age_factors defaults."""
    if not isinstance(table, dict) or not table:
        return False
    matched = 0
    for k, ref_v in _LEGACY_BASELINE_AGE_REF.items():
        if k in table:
            try:
                if abs(float(table[k]) - ref_v) > 1e-6:
                    return False
                matched += 1
            except (TypeError, ValueError):
                return False
    return matched >= 10


def _build_custom_empirical_age_map(dev_cfg: dict[str, Any], post_peak: float) -> tuple[dict[int, float] | None, bool]:
    """Return (custom_age_map, custom_post_peak) when empirical age curve was customized, else (None, False)."""
    table = dev_cfg.get("age_factors", {})
    custom_post = abs(post_peak - 0.01) > 1e-6
    has_custom_table = False
    if isinstance(table, dict) and table and not _is_legacy_default_age_table(table):
        for k, v in table.items():
            ks = str(k).strip()
            if not (ks.isascii() and ks.isdigit()):
                continue
            ai = int(ks)
            base = _EMP_AGE_DICT.get(ai)
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if base is None or abs(fv - base) > 1e-6:
                has_custom_table = True
                break
    if not has_custom_table and not custom_post:
        return None, False

    age_map = dict(_EMP_AGE_DICT)
    if custom_post:
        age_map[29] = max(0.0, post_peak)
    if has_custom_table and isinstance(table, dict):
        for k, v in table.items():
            ks = str(k).strip()
            if ks.isascii() and ks.isdigit():
                try:
                    fv = float(v)
                    if math.isfinite(fv):
                        age_map[int(ks)] = max(0.0, fv)
                except (TypeError, ValueError):
                    pass
    return age_map, custom_post


def _empirical_age_metrics(age: int, is_gk: bool, dev_cfg: dict[str, Any]) -> tuple[float, float]:
    """Return (remaining_effective_years, normalized_age_rate) honoring GK age shift & custom age curves across all years."""
    post_peak = float(dev_cfg.get("post_peak_age_factor", 0.01))
    gk_shift = max(0.0, min(6.0, float(dev_cfg.get("gk_age_shift", 2.5))))
    shift = gk_shift if is_gk else 0.0
    eff_age = max(15.0, float(age) - shift)
    age_map, custom_post = _build_custom_empirical_age_map(dev_cfg, post_peak)

    if age_map is None:
        cur_rate = _empirical_annual_weight(eff_age, post_peak)
        rem_years = 0.0
        for step in range(15):
            a_step = eff_age + step
            w = _empirical_annual_weight(a_step, post_peak)
            rem_years += w
            if w <= 0.002 and a_step > 29.0:
                break
        return rem_years, max(0.0, min(1.0, cur_rate))

    tail_fb = max(0.0, post_peak) if custom_post else max(0.0, post_peak * 0.4)

    def _custom_weight_at(a: float) -> float:
        if a <= 15.0:
            return age_map.get(15, 1.0)
        lo = int(math.floor(a))
        if a >= 29.0:
            if lo >= 29 and lo in age_map:
                frac = a - lo
                w_lo = age_map[lo]
                w_hi = age_map.get(lo + 1, tail_fb)
                return w_lo + (w_hi - w_lo) * frac
            return tail_fb
        frac = a - lo
        w_lo = age_map.get(lo, tail_fb)
        w_hi = age_map.get(lo + 1, tail_fb)
        return w_lo + (w_hi - w_lo) * frac

    cur_rate = _custom_weight_at(eff_age)
    rem_years = 0.0
    for step in range(15):
        a_step = eff_age + step
        w = _custom_weight_at(a_step)
        rem_years += w
        if w <= 0.002 and a_step > 29.0:
            break
    return rem_years, max(0.0, cur_rate)


def _empirical_prof_curve(prof: int) -> float:
    """Non-linear Professionalism floor (<7 bottlenecks heavily; 6-20 rises steadily)."""
    p = max(1.0, min(20.0, float(prof)))
    if p <= 6.0:
        return 0.10 + 0.35 * (((p - 1.0) / 5.0) ** 1.35)
    return 0.45 + 0.55 * ((p - 6.0) / 14.0)


def _empirical_drive(prof: int, amb: int, det: int, dev_cfg: dict[str, Any]) -> float:
    """Empirical personality drive: Prof (~2x Det/Amb), Amb, Det; zero Work Rate weight."""
    w_prof = float(dev_cfg.get("prof_weight", 0.50))
    w_amb = float(dev_cfg.get("amb_weight", 0.25))
    w_det = float(dev_cfg.get("det_weight", 0.25))
    # Default ratio 2:1:1; Work Rate intentionally excluded from CA growth.
    w_sum = max(1e-9, w_prof + w_amb + w_det)
    p_term = _empirical_prof_curve(prof)
    a_term = (max(1.0, min(20.0, float(amb))) / 20.0) ** 0.90
    d_term = (max(1.0, min(20.0, float(det))) / 20.0) ** 0.90
    drive = (w_prof * p_term + w_amb * a_term + w_det * d_term) / w_sum
    return max(0.05, min(1.0, drive))


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z * _INV_SQRT2))


def _expected_capped_gain(gap: float, mu: float, sigma: float) -> float:
    """Analytical E[min(gap, max(0, Normal(mu, sigma)))] for Projected CA."""
    if gap <= 0.0 or sigma <= 1e-9:
        return max(0.0, min(gap, mu))
    a = -mu / sigma
    b = (gap - mu) / sigma
    phi_a = math.exp(-0.5 * a * a) * _INV_SQRT2PI
    phi_b = math.exp(-0.5 * b * b) * _INV_SQRT2PI
    cdf_a = _norm_cdf(a)
    cdf_b = _norm_cdf(b)
    mid_part = mu * (cdf_b - cdf_a) + sigma * (phi_a - phi_b)
    tail_part = gap * (1.0 - cdf_b)
    return max(0.0, min(gap, mid_part + tail_part))


def compute_dev_prob(
    headroom: int,
    attitude: float,
    age_fac: float,
    durability: float,
    dev_cfg: dict[str, Any],
    *,
    gap_aware: bool | None = None,
) -> float:
    """Legacy rounded 0..99 development probability (preserved 100% for legacy dev_mode)."""
    if headroom <= 0:
        return 0.0
    use_gap_aware = bool(dev_cfg.get("gap_aware", False)) if gap_aware is None else gap_aware
    if use_gap_aware:
        base = attitude * durability
        ceil = min(1.0, base * (age_fac ** 0.35)) if age_fac > 0.0 else 0.0
        cap = 90.0 * age_fac * base
        prob = ceil / math.sqrt(1.0 + (ceil * headroom / max(1e-9, cap)) ** 2) if cap > 0.0 else 0.0
        raw_prob = prob * 100.0
    else:
        raw_prob = attitude * age_fac * durability * 100.0
    return round(max(0.0, min(99.0, raw_prob)), 1)


def _dev_cfg_key(dev_cfg: dict[str, Any]) -> tuple[Any, ...]:
    af = dev_cfg.get("age_factors")
    af_pairs: list[tuple[str, float]] = []
    if isinstance(af, dict):
        for k, v in af.items():
            try:
                fv = float(v)
                if math.isfinite(fv):
                    af_pairs.append((str(k), fv))
            except (TypeError, ValueError):
                continue
    af_items = tuple(sorted(af_pairs))
    return (
        normalize_dev_mode(dev_cfg.get("dev_mode", "empirical")),
        bool(dev_cfg.get("gap_aware", False)),
        float(dev_cfg.get("prof_weight", 0.50)),
        float(dev_cfg.get("amb_weight", 0.25)),
        float(dev_cfg.get("det_weight", 0.25 if normalize_dev_mode(dev_cfg.get("dev_mode", "empirical")) == "empirical" else 0.15)),
        float(dev_cfg.get("work_rate_weight", 0.10)),
        float(dev_cfg.get("natural_fitness_bonus", 0.06)),
        float(dev_cfg.get("injury_proneness_penalty", 0.0)),
        float(dev_cfg.get("post_peak_age_factor", 0.01)),
        float(dev_cfg.get("gk_age_shift", 2.5)),
        float(dev_cfg.get("annual_ca_scale", 15.0)),
        af_items,
    )


@lru_cache(maxsize=32)
def _compile_dev_kernel_cached(cfg_key: tuple[Any, ...]) -> tuple[Any, ...]:
    mode, gap_aware, w_prof, w_amb, w_det, w_wr, nf_bonus, inj_pen, post_peak, gk_shift_raw, ca_scale_raw, af_items = cfg_key
    is_emp = mode == "empirical"
    af_dict = dict(af_items)
    dev_cfg = {
        "dev_mode": mode,
        "gap_aware": gap_aware,
        "prof_weight": w_prof,
        "amb_weight": w_amb,
        "det_weight": w_det,
        "work_rate_weight": w_wr,
        "natural_fitness_bonus": nf_bonus,
        "injury_proneness_penalty": inj_pen,
        "post_peak_age_factor": post_peak,
        "gk_age_shift": gk_shift_raw,
        "annual_ca_scale": ca_scale_raw,
        "age_factors": af_dict,
    }
    ca_scale = max(2.0, min(40.0, ca_scale_raw))
    gk_shift = max(0.0, min(6.0, gk_shift_raw))
    if is_emp:
        w_sum = max(1e-9, w_prof + w_amb + w_det)
        prof_lut = tuple((w_prof * _empirical_prof_curve(v)) / w_sum for v in range(21))
        amb_lut = tuple((w_amb * ((max(1.0, min(20.0, float(v))) / 20.0) ** 0.90)) / w_sum for v in range(21))
        det_lut = tuple((w_det * ((max(1.0, min(20.0, float(v))) / 20.0) ** 0.90)) / w_sum for v in range(21))
        wr_lut = (0.0,) * 21
        avail_lut = tuple(max(0.80, min(1.08, 1.0 + nf_bonus * ((v - 10.0) / 10.0))) for v in range(21))
        age_out: list[tuple[float, float, float]] = []
        age_gk: list[tuple[float, float, float]] = []
        for age in range(65):
            ry_o, ar_o = _empirical_age_metrics(age, False, dev_cfg)
            eff_o = max(15.0, float(age))
            ec_o = 1.0 - (0.06 * max(0.0, (21.5 - eff_o) / 6.5))
            age_out.append((ry_o, ar_o, ec_o))

            ry_g, ar_g = _empirical_age_metrics(age, True, dev_cfg)
            eff_g = max(15.0, float(age) - gk_shift)
            ec_g = 1.0 - (0.06 * max(0.0, (21.5 - eff_g) / 6.5))
            age_gk.append((ry_g, ar_g, ec_g))
        return (
            True, gap_aware, ca_scale,
            prof_lut, amb_lut, det_lut, wr_lut, avail_lut,
            nf_bonus, inj_pen,
            tuple(age_out), tuple(age_gk), post_peak,
        )

    w_sum = max(1e-9, w_prof + w_amb + w_det + w_wr)
    prof_lut = tuple((w_prof * (v / 20.0)) / w_sum for v in range(21))
    amb_lut = tuple((w_amb * (v / 20.0)) / w_sum for v in range(21))
    det_lut = tuple((w_det * (v / 20.0)) / w_sum for v in range(21))
    wr_lut = tuple((w_wr * (v / 20.0)) / w_sum for v in range(21))
    avail_lut = (1.0,) * 21
    age_legacy = tuple(_age_factor(age, dev_cfg) for age in range(65))
    return (
        False, gap_aware, ca_scale,
        prof_lut, amb_lut, det_lut, wr_lut, avail_lut,
        nf_bonus, inj_pen,
        age_legacy, age_legacy, post_peak,
    )


def compile_dev_kernel(dev_cfg: dict[str, Any]) -> tuple[Any, ...]:
    """Return an immutable primitive LUT kernel shareable across sub-interpreters with zero imports."""
    return _compile_dev_kernel_cached(_dev_cfg_key(dev_cfg))


def _compute_empirical_metrics(
    ca: int,
    pa: int,
    headroom: int,
    age: int,
    is_gk: bool,
    prof: int,
    amb: int,
    det: int,
    nf: int,
    dev_cfg: dict[str, Any],
) -> tuple[float, float, float, float, float, float]:
    """Return (dev_pct, ga_dev_pct, proj_ca, drive, age_rate, availability) with ZERO injury_proneness."""
    kernel = compile_dev_kernel(dev_cfg)
    _, gap_aware, ca_scale, prof_lut, amb_lut, det_lut, _, avail_lut, _, _, age_out, age_gk, _ = kernel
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

    age_idx = 64 if age > 64 else (0 if age < 0 else age)
    rem_years, age_rate, early_cap_gt15 = (age_gk if is_gk else age_out)[age_idx]

    if headroom <= 0:
        return 0.0, 0.0, float(pa), drive, age_rate, availability

    cap_exp = ca_scale * rem_years * drive * availability
    s_term = 0.28 * cap_exp
    sigma = math.sqrt(36.0 + s_term * s_term)

    early_cap = early_cap_gt15 if headroom > 15 else 1.0
    z = (cap_exp - (headroom - 2.5)) / sigma
    ga_prob = _norm_cdf(z) * early_cap * 100.0
    ga_dev_pct = round(max(0.0, min(99.0, ga_prob)), 1)

    if gap_aware:
        dev_pct = ga_dev_pct
        exp_gain = _expected_capped_gain(float(headroom), cap_exp, sigma)
        proj_ca = round(min(float(pa), ca + exp_gain), 1)
    else:
        non_ga = round(max(0.0, min(99.0, drive * age_rate * availability * 100.0)), 1)
        dev_pct = non_ga
        proj_ca = round(min(float(pa), ca + headroom * (dev_pct / 100.0)), 1)

    return dev_pct, ga_dev_pct, proj_ca, drive, age_rate, availability


def _compute_projection(
    ca: int,
    pa: int | None,
    pa_code: int | None,
    age: int | None,
    pers_known: bool,
    prof: int,
    amb: int,
    pres: int,
    det: int,
    wr: int,
    nf: int,
    inj: int,
    cons: int,
    imp: int,
    dev_cfg: dict[str, Any],
    *,
    is_gk: bool = False,
) -> DevProjection:
    headroom = max(0, (pa - ca) if pa is not None else 0)
    mode = normalize_dev_mode(dev_cfg.get("dev_mode", "empirical"))

    if mode == "empirical":
        if age is not None:
            dev_prob, ga_dev_prob, proj_ca, drive, age_fac, durability = _compute_empirical_metrics(
                ca,
                pa if pa is not None else ca,
                headroom,
                age,
                is_gk,
                prof,
                amb,
                det,
                nf,
                dev_cfg,
            )
        else:
            drive = _empirical_drive(prof, amb, det, dev_cfg)
            nf_bonus = float(dev_cfg.get("natural_fitness_bonus", 0.06))
            durability = max(0.80, min(1.08, 1.0 + nf_bonus * ((nf - 10.0) / 10.0)))
            age_fac = None
            dev_prob = ga_dev_prob = proj_ca = None

        return DevProjection(
            ca=ca,
            pa=pa,
            pa_range_code=pa_code,
            headroom=headroom,
            dev_probability=dev_prob,
            ga_dev_probability=ga_dev_prob,
            projected_ca=proj_ca,
            attitude_score=round(drive * 100.0, 1),
            age_factor=round(age_fac, 3) if age_fac is not None else None,
            durability_factor=round(durability, 3),
            professionalism=prof,
            ambition=amb,
            determination=det,
            work_rate=wr,
            natural_fitness=nf,
            injury_proneness=inj,
            pressure=pres,
            consistency=cons,
            important_matches=imp,
            personality_known=pers_known,
        )

    # Legacy formula preserved 100% intact for toggle-back parity.
    w_prof = float(dev_cfg.get("prof_weight", 0.50))
    w_amb = float(dev_cfg.get("amb_weight", 0.25))
    w_det = float(dev_cfg.get("det_weight", 0.15))
    w_wr = float(dev_cfg.get("work_rate_weight", 0.10))
    w_sum = max(1e-9, w_prof + w_amb + w_det + w_wr)

    attitude = (
        w_prof * (prof / 20.0)
        + w_amb * (amb / 20.0)
        + w_det * (det / 20.0)
        + w_wr * (wr / 20.0)
    ) / w_sum
    attitude = max(0.05, min(1.0, attitude))

    age_fac = _age_factor(age, dev_cfg) if age is not None else None

    nf_bonus = float(dev_cfg.get("natural_fitness_bonus", 0.06))
    inj_pen = float(dev_cfg.get("injury_proneness_penalty", 0.0))
    durability = 1.0 + nf_bonus * ((nf - 10.0) / 10.0) - inj_pen * (inj / 20.0)
    durability = max(0.55, min(1.10, durability))

    dev_prob = ga_dev_prob = proj_ca = None
    if age_fac is not None:
        dev_prob = compute_dev_prob(headroom, attitude, age_fac, durability, dev_cfg)
        ga_dev_prob = (
            dev_prob
            if bool(dev_cfg.get("gap_aware", False))
            else compute_dev_prob(headroom, attitude, age_fac, durability, dev_cfg, gap_aware=True)
        )
        proj_ca = round(min(float(pa), ca + headroom * (dev_prob / 100.0)), 1) if pa is not None else float(ca)

    return DevProjection(
        ca=ca,
        pa=pa,
        pa_range_code=pa_code,
        headroom=headroom,
        dev_probability=dev_prob,
        ga_dev_probability=ga_dev_prob,
        projected_ca=proj_ca,
        attitude_score=round(attitude * 100.0, 1),
        age_factor=round(age_fac, 3) if age_fac is not None else None,
        durability_factor=round(durability, 3),
        professionalism=prof,
        ambition=amb,
        determination=det,
        work_rate=wr,
        natural_fitness=nf,
        injury_proneness=inj,
        pressure=pres,
        consistency=cons,
        important_matches=imp,
        personality_known=pers_known,
    )


def _is_pure_gk_player(player: Any) -> bool:
    pos = getattr(player, "positions", None)
    if pos is None:
        return False
    gk = int(getattr(pos, "gk", 0) or 0)
    if gk < 15:
        return False
    outfield_max = max(
        int(getattr(pos, f, 0) or 0)
        for f in ("dc", "dl", "dr", "wbl", "wbr", "dm", "mc", "ml", "mr", "amc", "aml", "amr", "stc")
    )
    return outfield_max < 15


def is_gk_pos_tuple(pos_tuple: tuple[int, ...] | bytes | None) -> bool:
    if not pos_tuple:
        return False
    return pos_tuple[0] >= 15 and (len(pos_tuple) == 1 or max(pos_tuple[1:]) < 15)


def compute_development(player: Any, dev_cfg: dict[str, Any]) -> DevProjection:
    """Estimate % likelihood of realizing remaining (PA - CA) headroom from hidden + visible stats."""
    ca = int(player.ability.current)
    pa = int(player.ability.potential) if player.ability.potential is not None else None
    pa_code = player.ability.potential_range_code

    attrs = player.attributes
    pers = player.personality
    pers_known = pers is not None

    prof = int(pers.professionalism) if pers is not None else 10
    amb = int(pers.ambition) if pers is not None else 10
    pressure = int(pers.pressure) if pers is not None else 10

    det = int(attrs.determination) if attrs is not None else 10
    wr = int(attrs.work_rate) if attrs is not None else 10
    nf = int(attrs.natural_fitness) if attrs is not None else 10
    inj = int(attrs.injury_proneness) if attrs is not None else 10
    cons = int(attrs.consistency) if attrs is not None else 10
    imp = int(attrs.important_matches) if attrs is not None else 10

    return _compute_projection(
        ca,
        pa,
        pa_code,
        player.age,
        pers_known,
        prof,
        amb,
        pressure,
        det,
        wr,
        nf,
        inj,
        cons,
        imp,
        dev_cfg,
        is_gk=_is_pure_gk_player(player),
    )


def compute_development_from_inputs(
    dev_inputs: tuple[int, ...],
    dev_cfg: dict[str, Any],
    *,
    is_gk: bool = False,
) -> DevProjection:
    """Same as compute_development but from the packed dev_inputs tuple instead of a live player object."""
    ca, pa_raw, pc_raw, age, pers_known, prof, amb, pres, det, wr, nf, inj, cons, imp = dev_inputs
    pa = None if pa_raw < 0 else pa_raw
    pa_code = None if pc_raw == -32768 else pc_raw
    return _compute_projection(
        ca,
        pa,
        pa_code,
        None if age < 0 else age,
        bool(pers_known),
        prof,
        amb,
        pres,
        det,
        wr,
        nf,
        inj,
        cons,
        imp,
        dev_cfg,
        is_gk=is_gk,
    )
