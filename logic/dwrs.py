# language: Python 3.14, file: dwrs.py, target: FM27 self-contained DWRS + Empirical 79-role rating engine
# Supports both "empirical" (late-Nov FM27 ver4 / 484k / 284k GK / Study 27 model, default ON)
# and "legacy" (original ElectroHugin/FM-Player-Analyzer 4-knot port).
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import cached_property
from operator import attrgetter
from pathlib import Path
from typing import Any

from fast_kernels import compile_plan_offset_eval

# Canonical 47 visible attributes from Constants.cpp + 3 hidden HG attributes.
ATTR_NAMES: tuple[str, ...] = (
    "One vs One",
    "Acceleration",
    "Aerial Reach",
    "Aggression",
    "Agility",
    "Anticipation",
    "Balance",
    "Bravery",
    "Command of Area",
    "Concentration",
    "Composure",
    "Corners",
    "Crossing",
    "Decisions",
    "Determination",
    "Dribbling",
    "Finishing",
    "First Touch",
    "Flair",
    "Handling",
    "Heading",
    "Jumping Reach",
    "Kicking",
    "Leadership",
    "Long Shots",
    "Marking",
    "Off the Ball",
    "Pace",
    "Passing",
    "Positioning",
    "Reflexes",
    "Rushing Out (Tendency)",
    "Stamina",
    "Strength",
    "Tackling",
    "Teamwork",
    "Technique",
    "Throwing",
    "Vision",
    "Work Rate",
    "Communication",
    "Eccentricity",
    "Natural Fitness",
    "Free Kick Taking",
    "Long Throws",
    "Penalty Taking",
    "Punching",
    "Consistency",
    "Important Matches",
    "Pressure",
)

HIDDEN_HG_ATTRS: frozenset[str] = frozenset(
    {"Consistency", "Important Matches", "Pressure"}
)

HIDDEN_EMPIRICAL_ATTRS: frozenset[str] = frozenset(
    {"Consistency", "Important Matches", "Pressure", "Professionalism", "Sportsmanship"}
)

GK_ATTR_NAMES: frozenset[str] = frozenset(
    {
        "Handling",
        "Aerial Reach",
        "Command of Area",
        "Communication",
        "Kicking",
        "Throwing",
        "One vs One",
        "Reflexes",
        "Eccentricity",
        "Rushing Out (Tendency)",
        "Punching",
    }
)

# ElectroHugin FM27 GK match-stat weights (BuiltinRatingProfiles.cpp, legacy mode).
GOALKEEPER_WEIGHTS: dict[str, float] = {
    "Anticipation": 12.0,
    "Handling": 12.0,
    "Reflexes": 12.0,
    "Positioning": 12.0,
    "Concentration": 8.0,
    "Communication": 8.0,
    "One vs One": 8.0,
    "Agility": 8.0,
    "Aerial Reach": 4.0,
    "Command of Area": 4.0,
    "Composure": 4.0,
    "Kicking": 2.0,
    "Throwing": 2.0,
    "Bravery": 2.0,
    "Decisions": 2.0,
}

# Mapping from FM27 canonical attribute name to (fmsave_container, field_name).
ATTR_TO_FMSAVE: dict[str, tuple[str, str]] = {
    "One vs One": ("attributes", "one_on_ones"),
    "Acceleration": ("attributes", "acceleration"),
    "Aerial Reach": ("attributes", "aerial_reach"),
    "Aggression": ("attributes", "aggression"),
    "Agility": ("attributes", "agility"),
    "Anticipation": ("attributes", "anticipation"),
    "Balance": ("attributes", "balance"),
    "Bravery": ("attributes", "bravery"),
    "Command of Area": ("attributes", "command_of_area"),
    "Concentration": ("attributes", "concentration"),
    "Composure": ("attributes", "composure"),
    "Corners": ("attributes", "corners"),
    "Crossing": ("attributes", "crossing"),
    "Decisions": ("attributes", "decisions"),
    "Determination": ("attributes", "determination"),
    "Dribbling": ("attributes", "dribbling"),
    "Finishing": ("attributes", "finishing"),
    "First Touch": ("attributes", "first_touch"),
    "Flair": ("attributes", "flair"),
    "Handling": ("attributes", "handling"),
    "Heading": ("attributes", "heading"),
    "Jumping Reach": ("attributes", "jumping_reach"),
    "Kicking": ("attributes", "kicking"),
    "Leadership": ("attributes", "leadership"),
    "Long Shots": ("attributes", "long_shots"),
    "Marking": ("attributes", "marking"),
    "Off the Ball": ("attributes", "off_the_ball"),
    "Pace": ("attributes", "pace"),
    "Passing": ("attributes", "passing"),
    "Positioning": ("attributes", "positioning"),
    "Reflexes": ("attributes", "reflexes"),
    "Rushing Out (Tendency)": ("attributes", "rushing_out"),
    "Stamina": ("attributes", "stamina"),
    "Strength": ("attributes", "strength"),
    "Tackling": ("attributes", "tackling"),
    "Teamwork": ("attributes", "teamwork"),
    "Technique": ("attributes", "technique"),
    "Throwing": ("attributes", "throwing"),
    "Vision": ("attributes", "vision"),
    "Work Rate": ("attributes", "work_rate"),
    "Communication": ("attributes", "communication"),
    "Eccentricity": ("attributes", "eccentricity"),
    "Natural Fitness": ("attributes", "natural_fitness"),
    "Free Kick Taking": ("attributes", "free_kick_taking"),
    "Long Throws": ("attributes", "long_throws"),
    "Penalty Taking": ("attributes", "penalty_taking"),
    "Punching": ("attributes", "punching"),
    "Consistency": ("attributes", "consistency"),
    "Important Matches": ("attributes", "important_matches"),
    "Pressure": ("personality", "pressure"),
}

# Ordered tuple of all 50 canonical display attributes for SQLite/UI column indexing.
ATTR_LIST: tuple[str, ...] = tuple(ATTR_TO_FMSAVE.keys())
ATTR_INDEX: dict[str, int] = {name: i for i, name in enumerate(ATTR_LIST)}
ATTR_FMSAVE_SPECS: tuple[tuple[str, str], ...] = tuple(ATTR_TO_FMSAVE[name] for name in ATTR_LIST)

# Extra empirical slots appended at bytes 50..53 of player attr_vec (leaving 0..49 untouched).
VEC_IDX_PROF = 50
VEC_IDX_SPORT = 51
VEC_IDX_LEFT_FOOT = 52
VEC_IDX_RIGHT_FOOT = 53
ATTR_VEC_LEN = 54

_IDX_PACE = ATTR_INDEX["Pace"]
_IDX_ACC = ATTR_INDEX["Acceleration"]

# Canonical FM27 position keys in definitions_fm27.json -> fmsave Positions field.
POSITION_TO_FMSAVE: tuple[tuple[str, str], ...] = (
    ("GK", "gk"),
    ("D (C)", "dc"),
    ("D (L)", "dl"),
    ("D (R)", "dr"),
    ("WB (L)", "wbl"),
    ("WB (R)", "wbr"),
    ("DM", "dm"),
    ("M (C)", "mc"),
    ("M (L)", "ml"),
    ("M (R)", "mr"),
    ("AM (C)", "amc"),
    ("AM (L)", "aml"),
    ("AM (R)", "amr"),
    ("ST (C)", "stc"),
)
POS_INDEX: dict[str, int] = {label: i for i, (label, _) in enumerate(POSITION_TO_FMSAVE)}
POS_FAMILIARITY_ATTR = "Position Familiarity"
POS_FAMILIARITY_MAX = 1_000_000.0
VALID_FAMILIARITY_SCOPES: tuple[str, ...] = ("both", "positions", "roles")

# FM27 official 1..20 position familiarity bands: (min_rating, max_rating, label, hex_color).
FM_FAMILIARITY_DEGREES: tuple[tuple[int, int, str, str], ...] = (
    (18, 20, "Natural", "#22c55e"),
    (15, 17, "Accomplished", "#84cc16"),
    (12, 14, "Competent", "#eab308"),
    (9, 11, "Unconvincing", "#f97316"),
    (5, 8, "Awkward", "#ef4444"),
    (2, 4, "Makeshift", "#b91c1c"),
    (1, 1, "Ineffectual", "#7f1d1d"),
)


def familiarity_degree_info(rating: int) -> tuple[str, str]:
    """Return (FM degree label, hex color) for a 1..20 position familiarity value."""
    val = max(1, min(20, int(rating)))
    for lo, hi, lbl, col in FM_FAMILIARITY_DEGREES:
        if lo <= val <= hi:
            return lbl, col
    return "Ineffectual", "#7f1d1d"


def _pos_labels_to_mask(labels: tuple[str, ...] | list[str]) -> int:
    mask = 0
    for lbl in labels:
        idx = POS_INDEX.get(lbl)
        if idx is not None:
            mask |= 1 << idx
    return mask


GROUP_POS_MASKS: dict[str, int] = {
    "GK": _pos_labels_to_mask(("GK",)),
    "CB": _pos_labels_to_mask(("D (C)",)),
    "FB/WB": _pos_labels_to_mask(("D (L)", "D (R)", "WB (L)", "WB (R)")),
    "DM": _pos_labels_to_mask(("DM",)),
    "CM": _pos_labels_to_mask(("M (C)",)),
    "WM": _pos_labels_to_mask(("M (L)", "M (R)")),
    "WM/W": _pos_labels_to_mask(("M (L)", "M (R)", "AM (L)", "AM (R)")),
    "CM/AM": _pos_labels_to_mask(("M (C)", "AM (C)")),
    "AM/W": _pos_labels_to_mask(("AM (C)", "AM (L)", "AM (R)")),
    "ST": _pos_labels_to_mask(("ST (C)",)),
}

_POS_LABELS: tuple[str, ...] = tuple(label for label, _ in POSITION_TO_FMSAVE)
_POS_GETTER = attrgetter(*(field for _, field in POSITION_TO_FMSAVE))
_ATTR_49_FIELDS: tuple[str, ...] = tuple(field for container, field in ATTR_FMSAVE_SPECS if container == "attributes")
_ATTR_49_GETTER = attrgetter(*_ATTR_49_FIELDS)
_PERS_3_GETTER = attrgetter("pressure", "professionalism", "sportsmanship")
_POS_MASK_TEXT_CACHE: dict[int, str] = {}


def decode_pos_mask(mask: int) -> str:
    """O(1) cached decode of a 14-bit position bitmask into canonical comma-separated FM27 labels."""
    cached = _POS_MASK_TEXT_CACHE.get(mask)
    if cached is not None:
        return cached
    if mask == 0:
        text = ""
    else:
        text = ", ".join(_POS_LABELS[i] for i in range(14) if mask & (1 << i))
    _POS_MASK_TEXT_CACHE[mask] = text
    return text

ROLE_KEY_RATIO = 1.5
MINIMUM_COVERAGE = 0.7
VALID_RATING_MODES = ("empirical", "strict", "legacy", "positional_blank", "role_blank")
STRICT_DROP_OUTFIELD: frozenset[str] = frozenset(
    {"Determination", "Decisions", "Composure", "Heading", "Important Matches"}
)
STRICT_STRATUM_DROPS: dict[str, frozenset[str]] = {
    "FB": frozenset({"Finishing", "Vision"}),
    "WB": frozenset({"Finishing", "Vision"}),
    "FB_WB": frozenset({"Finishing", "Vision"}),
    "DM": frozenset({"Long Shots"}),
}

CANONICAL_POSITION_GROUPS: tuple[tuple[str, str, str, bool], ...] = (
    ("GK", "Goalkeeper", "GK", True),
    ("CB", "Centre-Back", "CB", False),
    ("FB/WB", "Full / Wing-Back", "FB_WB", False),
    ("DM", "Defensive Mid", "DM", False),
    ("CM", "Central Mid", "CM", False),
    ("WM", "Wide Mid", "WM", False),
    ("WM/W", "Wide Mid / Wing", "WM_W", False),
    ("CM/AM", "Central / Att Mid", "CM_AM", False),
    ("AM/W", "AM / Winger", "AM", False),
    ("ST", "Striker", "ST", False),
)
STRATUM_TO_GROUP: dict[str, str] = {
    "GK": "GK",
    "CB": "CB",
    "FB": "FB/WB",
    "WB": "FB/WB",
    "FB_WB": "FB/WB",
    "DM": "DM",
    "CM": "CM",
    "WM": "WM",
    "WM_W": "WM/W",
    "CM_AM": "CM/AM",
    "AM": "AM/W",
    "W": "AM/W",
    "ST": "ST",
}
CUSTOMIZABLE_OUTFIELD_ATTRS: tuple[str, ...] = tuple(
    [a for a in ATTR_NAMES if a not in GK_ATTR_NAMES]
    + ["PacAccSynergy", "Weak Foot", POS_FAMILIARITY_ATTR, "Professionalism", "Sportsmanship"]
)
CUSTOMIZABLE_GK_ATTRS: tuple[str, ...] = tuple(
    list(GK_ATTR_NAMES)
    + [
        "Agility", "Acceleration", "Pace", "Jumping Reach", "Strength", "Balance",
        "Stamina", "Natural Fitness", "Anticipation", "Bravery", "Composure",
        "Concentration", "Decisions", "Determination", "Leadership", "Positioning",
        "Teamwork", "Vision", "Work Rate", "Passing", "First Touch", "Technique",
        POS_FAMILIARITY_ATTR,
        "Consistency", "Important Matches", "Pressure", "Professionalism", "Sportsmanship",
    ]
)
_SYNERGY_COMPONENT_OUTFIELD: frozenset[str] = frozenset(
    a for a in CUSTOMIZABLE_OUTFIELD_ATTRS if a != "PacAccSynergy"
)
_SYNERGY_COMPONENT_GK: frozenset[str] = frozenset(CUSTOMIZABLE_GK_ATTRS)
_SYNERGY_COMPONENT_ALL: frozenset[str] = _SYNERGY_COMPONENT_OUTFIELD | _SYNERGY_COMPONENT_GK
_BUILTIN_RESERVED_ATTRS: frozenset[str] = frozenset(CUSTOMIZABLE_OUTFIELD_ATTRS) | frozenset(CUSTOMIZABLE_GK_ATTRS)


def normalize_pos_familiarity_boost(raw: Any) -> float:
    if isinstance(raw, bool):
        return 0.0
    try:
        num = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(num):
        return 0.0
    return round(max(-POS_FAMILIARITY_MAX, min(POS_FAMILIARITY_MAX, num)), 4)


def normalize_pos_familiarity_scope(raw: Any) -> str:
    val = str(raw or "both").strip().lower()
    return val if val in VALID_FAMILIARITY_SCOPES else "both"


def normalize_custom_role_familiarity(raw: Any) -> dict[str, float]:
    """Sanitize optional direct per-role Position Familiarity weight overrides (explicit 0.0 preserved)."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for role_id, val in raw.items():
        rid = str(role_id).strip() if isinstance(role_id, str) else ""
        if not rid or isinstance(val, bool):
            continue
        try:
            num = float(val)
        except (TypeError, ValueError):
            continue
        if math.isfinite(num) and -POS_FAMILIARITY_MAX <= num <= POS_FAMILIARITY_MAX:
            out[rid] = round(num, 4)
    return out


def normalize_custom_synergies(raw: Any) -> list[dict[str, Any]]:
    """Sanitize user-defined multi-attribute synergies ({name, attrs, pool})."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        raw_attrs = entry.get("attrs")
        if not isinstance(raw_attrs, (list, tuple)):
            continue
        cleaned_attrs: list[str] = []
        seen_a: set[str] = set()
        for a in raw_attrs:
            sa = str(a).strip() if isinstance(a, str) else ""
            if sa and sa in _SYNERGY_COMPONENT_ALL and sa not in seen_a:
                seen_a.add(sa)
                cleaned_attrs.append(sa)
        if len(cleaned_attrs) < 2 or len(cleaned_attrs) > 8:
            continue
        raw_name = str(entry.get("name") or "").strip()
        if not raw_name:
            raw_name = " × ".join(cleaned_attrs)
        raw_name = raw_name[:48].strip()
        if not raw_name or raw_name in _BUILTIN_RESERVED_ATTRS or raw_name.lower() in seen_names:
            continue
        in_out = all(a in _SYNERGY_COMPONENT_OUTFIELD for a in cleaned_attrs)
        in_gk = all(a in _SYNERGY_COMPONENT_GK for a in cleaned_attrs)
        if not in_out and not in_gk:
            # Reject invalid mixes containing both outfield-only and GK-only attributes.
            continue
        req_pool = str(entry.get("pool") or "").strip().lower()
        if req_pool == "both" and in_out and in_gk:
            pool = "both"
        elif req_pool == "gk" and in_gk:
            pool = "gk"
        elif req_pool == "outfield" and in_out:
            pool = "outfield"
        elif in_out and in_gk:
            pool = "both"
        elif in_gk:
            pool = "gk"
        else:
            pool = "outfield"
        seen_names.add(raw_name.lower())
        out.append({"name": raw_name, "attrs": cleaned_attrs, "pool": pool})
    return out


def _eval_curve_interp20(shape: tuple[float, ...], p: float) -> float:
    """Evaluate a 20-point [0..1] response curve at normalized scalar p in [0..1]."""
    if p <= 0.0:
        return shape[0]
    if p >= 1.0:
        return shape[19]
    t = p * 19.0
    lo = int(t)
    if lo >= 19:
        return shape[19]
    frac = t - lo
    return shape[lo] + (shape[lo + 1] - shape[lo]) * frac


def _max_pos_for_mask(pos_tuple: tuple[int, ...] | bytes | None, pos_mask: int) -> int:
    if not pos_tuple or not pos_mask:
        return 0
    best = 0
    n = len(pos_tuple)
    m = pos_mask
    bit = 0
    while m and bit < n:
        if m & 1:
            v = pos_tuple[bit]
            if v > best:
                best = v
        m >>= 1
        bit += 1
    return 20 if best > 20 else best


def normalize_custom_weights(raw: Any) -> dict[str, dict[str, float]]:
    """Sanitize optional per-position-group custom attribute weight overrides."""
    if not isinstance(raw, dict):
        return {}
    valid_groups = {g[0] for g in CANONICAL_POSITION_GROUPS}
    out: dict[str, dict[str, float]] = {}
    for group_key, attr_map in raw.items():
        gk = STRATUM_TO_GROUP.get(str(group_key), str(group_key))
        if gk not in valid_groups or not isinstance(attr_map, dict):
            continue
        cleaned: dict[str, float] = {}
        for attr, val in attr_map.items():
            if not isinstance(attr, str) or isinstance(val, bool):
                continue
            try:
                num = float(val)
            except (TypeError, ValueError):
                continue
            lim = POS_FAMILIARITY_MAX if attr == POS_FAMILIARITY_ATTR else 500.0
            if math.isfinite(num) and -lim <= num <= lim:  # finite and bounded (negative = penalize high attribute)
                cleaned[attr] = round(num, 4)
        if cleaned:
            out[gk] = cleaned
    return out


def normalize_custom_curves(raw: Any) -> dict[str, dict[str, list[float]]]:
    """Sanitize optional per-attribute 20-point [0..1] response curves for outfield and gk."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, list[float]]] = {}
    for pool in ("outfield", "gk"):
        sub = raw.get(pool)
        if not isinstance(sub, dict):
            continue
        cleaned_pool: dict[str, list[float]] = {}
        for attr, pts in sub.items():
            if not isinstance(attr, str) or not isinstance(pts, (list, tuple)) or len(pts) != 20:
                continue
            vals: list[float] = []
            valid = True
            for x in pts:
                if isinstance(x, bool):
                    valid = False
                    break
                try:
                    num = float(x)
                except (TypeError, ValueError):
                    valid = False
                    break
                if not math.isfinite(num):
                    valid = False
                    break
                vals.append(round(0.0 if num < 0.0 else (1.0 if num > 1.0 else num), 6))
            if valid:
                cleaned_pool[attr] = vals
        if cleaned_pool:
            out[pool] = cleaned_pool
    return out


def normalize_custom_role_mods(raw: Any) -> dict[str, dict[str, float]]:
    """Sanitize optional per-role attribute tilt modifiers (-2.0 .. +2.0) across all 79 roles."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, float]] = {}
    for role_id, attr_map in raw.items():
        if not isinstance(role_id, str) or not role_id.strip() or not isinstance(attr_map, dict):
            continue
        cleaned: dict[str, float] = {}
        for attr, val in attr_map.items():
            if not isinstance(attr, str) or isinstance(val, bool):
                continue
            try:
                num = float(val)
            except (TypeError, ValueError):
                continue
            if num == num and -2.0 <= num <= 2.0:
                cleaned[attr] = round(num, 4)
        if cleaned:
            out[role_id.strip()] = cleaned
    return out


def normalize_custom_role_weights(raw: Any) -> dict[str, dict[str, float]]:
    """Sanitize optional standalone per-role direct weights (-500..+500) that bypass Position Groups & Role Share."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, float]] = {}
    for role_id, attr_map in raw.items():
        rid = str(role_id).strip() if isinstance(role_id, str) else ""
        if not rid or not isinstance(attr_map, dict):
            continue
        cleaned: dict[str, float] = {}
        for attr, val in attr_map.items():
            if not isinstance(attr, str) or isinstance(val, bool):
                continue
            try:
                num = float(val)
            except (TypeError, ValueError):
                continue
            lim = POS_FAMILIARITY_MAX if attr == POS_FAMILIARITY_ATTR else 500.0
            if math.isfinite(num) and -lim <= num <= lim and abs(num) >= 1e-6:
                cleaned[attr] = round(num, 4)
        # Preserve empty dict {} when a role is explicitly enabled in standalone mode (e.g. after Set All to 0)
        out[rid] = cleaned
    return out


def normalize_rating_mode(mode: Any) -> str:
    val = str(mode or "strict").strip().lower()
    return val if val in VALID_RATING_MODES else "strict"


@dataclass(frozen=True, slots=True)
class RatingCurve:
    """Monotonic 20-point attribute curve normalized to [0, 1] shape."""

    weight: float
    shape: tuple[float, ...]
    baseline: float = 0.0

    @classmethod
    def linear(cls, weight: float) -> RatingCurve:
        return cls(weight=weight, shape=tuple(i / 19.0 for i in range(20)))


def isotonic_fit(values: list[float]) -> list[float]:
    """Pool-adjacent-violators non-decreasing regression (RatingCurve.cpp)."""
    blocks: list[list[float | int]] = []
    for v in values:
        blocks.append([float(v), 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            right_mean, right_count = blocks.pop()
            left_mean, left_count = blocks[-1]
            total_count = int(left_count) + int(right_count)
            blocks[-1][0] = (
                float(left_mean) * (int(left_count) / total_count)
                + float(right_mean) * (int(right_count) / total_count)
            )
            blocks[-1][1] = total_count
    out: list[float] = []
    for mean, count in blocks:
        out.extend([float(mean)] * int(count))
    return out


def harvestgreen_curve(points: list[float], cutoff: float = 4.0) -> RatingCurve:
    """Build 4-knot (1, 6, 12, 18) monotonic curve with plateau at 18..20 (legacy mode)."""
    fit = isotonic_fit(points)
    total = fit[-1] - fit[0]
    if total <= cutoff:
        return RatingCurve.linear(0.0)
    knots = (1, 6, 12, 18)
    shape: list[float] = []
    for x in range(1, 21):
        if x >= 18:
            shape.append(1.0)
            continue
        seg = 0
        while x > knots[seg + 1]:
            seg += 1
        frac = (x - knots[seg]) / (knots[seg + 1] - knots[seg])
        val = (fit[seg] - fit[0] + (fit[seg + 1] - fit[seg]) * frac) / total
        shape.append(val)
    return RatingCurve(weight=total, shape=tuple(shape))


@dataclass(frozen=True, slots=True)
class AttributePlan:
    """Compiled attribute weight vector across values 1..20."""

    attr: str
    weight: float
    contributions: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class RolePlan:
    """Compiled rating plan for one of the 79 FM27 roles."""

    role: str
    phase: str
    is_gk: bool
    denominator: float
    min_coverage: float
    attributes: tuple[AttributePlan, ...]
    vec_items: tuple[tuple[int, float, tuple[float, ...]], ...]
    prof_item: tuple[float, tuple[float, ...]] | None = None
    sport_item: tuple[float, tuple[float, ...]] | None = None
    weak_foot_item: tuple[float, tuple[float, ...]] | None = None
    pos_fam_item: tuple[int, float, tuple[float, ...]] | None = None
    # Each synergy: (signed_weight, optional_20pt_out_curve, terms)
    # Each term: (kind: 0=attr_vec|1=weak_foot|2=pos_fam, idx_0_51, pos_mask_14b, shape_21)
    synergies: tuple[tuple[float, tuple[float, ...] | None, tuple[tuple[int, int, int, tuple[float, ...]], ...]], ...] = ()


class DwrsEngine:
    """Dual-mode FM27 rating engine covering all 79 in/out-of-possession roles."""

    def __init__(
        self,
        definitions_path: Path,
        harvestgreen_path: Path,
        *,
        rating_mode: str = "strict",
        empirical_path: Path | None = None,
        role_share: float = 0.33,
        gk_role_share: float = 0.20,
        key_factor: float = 1.5,
        preferable_factor: float = 1.2,
        cutoff_pp: float = 4.0,
        include_hidden_hg: bool = True,
        custom_weights: dict[str, dict[str, float]] | None = None,
        custom_curves: dict[str, dict[str, list[float]]] | None = None,
        custom_role_mods: dict[str, dict[str, float]] | None = None,
        custom_role_weights: dict[str, dict[str, float]] | None = None,
        pos_familiarity_boost: float = 0.0,
        pos_familiarity_scope: str = "both",
        custom_role_familiarity: dict[str, float] | None = None,
        custom_synergies: list[dict[str, Any]] | None = None,
    ) -> None:
        self.rating_mode = normalize_rating_mode(rating_mode)
        self.role_share = float(role_share)
        self.gk_role_share = float(gk_role_share)
        self.key_factor = float(key_factor)
        self.preferable_factor = float(preferable_factor)
        self.cutoff_pp = float(cutoff_pp)
        self.include_hidden_hg = bool(include_hidden_hg)
        self.custom_weights: dict[str, dict[str, float]] = normalize_custom_weights(custom_weights)
        self.custom_curves: dict[str, dict[str, list[float]]] = normalize_custom_curves(custom_curves)
        self.custom_role_mods: dict[str, dict[str, float]] = normalize_custom_role_mods(custom_role_mods)
        self.custom_role_weights: dict[str, dict[str, float]] = normalize_custom_role_weights(custom_role_weights)
        self.pos_familiarity_boost: float = normalize_pos_familiarity_boost(pos_familiarity_boost)
        self.pos_familiarity_scope: str = normalize_pos_familiarity_scope(pos_familiarity_scope)
        self.custom_role_familiarity: dict[str, float] = normalize_custom_role_familiarity(custom_role_familiarity)
        self.custom_synergies: list[dict[str, Any]] = normalize_custom_synergies(custom_synergies)

        with open(definitions_path, encoding="utf-8") as f:
            defs = json.load(f)
        self._harvestgreen_path = harvestgreen_path
        self._empirical_path = empirical_path or (definitions_path.parent / "fm27_empirical_model.json")

        self.role_display: dict[str, str] = {}
        for roles in defs["player_roles"].values():
            self.role_display.update(roles)

        self.gk_roles: frozenset[str] = frozenset(defs["player_roles"]["Goalkeepers"].keys())
        self.role_phases: dict[str, str] = dict(defs["role_phases"])
        self.role_weights: dict[str, dict[str, list[str]]] = dict(defs["role_specific_weights"])
        self.position_to_roles: dict[str, list[str]] = dict(defs["position_to_role_mapping"])
        self.valid_roles: tuple[str, ...] = tuple(sorted(self.role_weights.keys()))
        self.outfield_roles: tuple[str, ...] = tuple(r for r in self.valid_roles if r not in self.gk_roles)
        self.role_pos_masks: dict[str, int] = {}
        for pos_lbl, mapped_roles in self.position_to_roles.items():
            idx = POS_INDEX.get(pos_lbl)
            if idx is None:
                continue
            bit = 1 << idx
            for r in mapped_roles:
                self.role_pos_masks[r] = self.role_pos_masks.get(r, 0) | bit

    @cached_property
    def _empirical_data(self) -> dict[str, Any]:
        with open(self._empirical_path, encoding="utf-8") as f:
            return json.load(f)

    @cached_property
    def base_curves(self) -> dict[str, RatingCurve]:
        if self.rating_mode in ("empirical", "strict", "positional_blank", "role_blank"):
            emp = self._empirical_data
            st_weights = emp["strata"]["ST"]
            raw_curves = emp["outfield_curves"]
            strict = self.rating_mode == "strict"
            out: dict[str, RatingCurve] = {}
            for name in ATTR_NAMES:
                shape_list = raw_curves.get(name)
                if name in HIDDEN_EMPIRICAL_ATTRS and not self.include_hidden_hg:
                    out[name] = RatingCurve.linear(0.0)
                elif strict and name in STRICT_DROP_OUTFIELD:
                    out[name] = RatingCurve.linear(0.0)
                elif shape_list is not None and st_weights.get(name, 0.0) > 0.0:
                    out[name] = RatingCurve(
                        weight=float(st_weights[name]),
                        shape=tuple(float(v) for v in shape_list),
                    )
                else:
                    out[name] = RatingCurve.linear(0.0)
            return out

        with open(self._harvestgreen_path, encoding="utf-8") as f:
            hg = json.load(f)
        curves = {name: RatingCurve.linear(0.0) for name in ATTR_NAMES}
        for rec in hg["records"]:
            name = rec["attribute"]
            orig = rec.get("original")
            if orig is None:
                continue
            if name in HIDDEN_HG_ATTRS and not self.include_hidden_hg:
                continue
            if name in curves:
                curves[name] = harvestgreen_curve(orig, self.cutoff_pp)
        return curves

    @cached_property
    def plans(self) -> dict[str, RolePlan]:
        if self.rating_mode in ("empirical", "strict", "positional_blank", "role_blank"):
            return self._compile_empirical()
        return self._compile_legacy()

    def _synergy_defs_for_pool(self, is_gk: bool) -> dict[str, tuple[str, ...]]:
        defs_map: dict[str, tuple[str, ...]] = {}
        if not is_gk:
            defs_map["PacAccSynergy"] = ("Pace", "Acceleration")
        want_pool = "gk" if is_gk else "outfield"
        for syn in self.custom_synergies:
            sp = syn.get("pool", "both")
            if sp == "both" or sp == want_pool:
                defs_map[syn["name"]] = tuple(syn["attrs"])
        return defs_map

    def _effective_pos_familiarity_weight(
        self,
        role: str,
        group_key: str,
        *,
        is_positional_eval: bool,
        standalone_weights: dict[str, float] | None,
    ) -> float:
        # Pure positional evaluations ignore per-role familiarity overrides in positional_blank mode;
        # in strict mode, explicit per-role familiarity overrides still apply to individual roles (while _strict_engine strips them for pure positional group scores).
        if is_positional_eval:
            if self.rating_mode != "positional_blank" and role in self.custom_role_familiarity:
                return float(self.custom_role_familiarity[role])
            pos_ov = self.custom_weights.get(group_key)
            if pos_ov is not None and POS_FAMILIARITY_ATTR in pos_ov:
                return float(pos_ov[POS_FAMILIARITY_ATTR])
            return self.pos_familiarity_boost if self.pos_familiarity_scope in ("positions", "both") else 0.0
        # Role evaluations: per-role explicit override > standalone role weight > per-position override > global (if scope matches) > 0.0
        if role in self.custom_role_familiarity:
            return float(self.custom_role_familiarity[role])
        if standalone_weights is not None:
            if POS_FAMILIARITY_ATTR in standalone_weights:
                return float(standalone_weights[POS_FAMILIARITY_ATTR])
            return self.pos_familiarity_boost if self.pos_familiarity_scope in ("roles", "both") else 0.0
        pos_ov = self.custom_weights.get(group_key)
        if pos_ov is not None and POS_FAMILIARITY_ATTR in pos_ov:
            return float(pos_ov[POS_FAMILIARITY_ATTR])
        return self.pos_familiarity_boost if self.pos_familiarity_scope in ("roles", "both") else 0.0

    def _compile_synergy_item(
        self,
        syn_name: str,
        syn_attrs: tuple[str, ...],
        w: float,
        curves: dict[str, tuple[float, ...]],
        out_curves: dict[str, tuple[float, ...]],
        linear_shape: tuple[float, ...],
        pos_mask: int,
        is_gk: bool,
    ) -> tuple[tuple[float, tuple[float, ...] | None, tuple[tuple[int, int, int, tuple[float, ...]], ...]], bool] | None:
        if not self.include_hidden_hg and any(a in HIDDEN_EMPIRICAL_ATTRS for a in syn_attrs):
            return None
        terms: list[tuple[int, int, int, tuple[float, ...]]] = []
        uses_optional = False
        for a in syn_attrs:
            a_shape = (
                out_curves.get(a, linear_shape)
                if syn_name == "PacAccSynergy" and a in out_curves
                else curves.get(a, linear_shape)
            )
            s21 = (0.0,) + a_shape
            if a in ATTR_INDEX:
                terms.append((0, ATTR_INDEX[a], 0, s21))
            elif a == "Professionalism":
                terms.append((0, VEC_IDX_PROF, 0, s21))
                uses_optional = True
            elif a == "Sportsmanship":
                terms.append((0, VEC_IDX_SPORT, 0, s21))
                uses_optional = True
            elif a == "Weak Foot":
                terms.append((1, 0, 0, s21))
                uses_optional = True
            elif a == POS_FAMILIARITY_ATTR:
                terms.append((2, 0, pos_mask, s21))
                uses_optional = True
        if len(terms) < 2:
            return None
        pool_key = "gk" if is_gk else "outfield"
        custom_syn_curve = self.custom_curves.get(pool_key, {}).get(syn_name)
        if custom_syn_curve is not None and not all(abs(a - b) < 1e-6 for a, b in zip(custom_syn_curve, linear_shape)):
            out_curve_t: tuple[float, ...] | None = tuple(custom_syn_curve)
        else:
            out_curve_t = None
        return (w, out_curve_t, tuple(terms)), uses_optional

    def _compile_empirical(self) -> dict[str, RolePlan]:
        emp = self._empirical_data
        out_curves: dict[str, tuple[float, ...]] = {
            k: tuple(float(v) for v in arr) for k, arr in emp["outfield_curves"].items()
        }
        gk_curves: dict[str, tuple[float, ...]] = {
            k: tuple(float(v) for v in arr) for k, arr in emp["gk_curves"].items()
        }
        for attr, pts in self.custom_curves.get("outfield", {}).items():
            out_curves[attr] = tuple(pts)
        for attr, pts in self.custom_curves.get("gk", {}).items():
            gk_curves[attr] = tuple(pts)
        strata: dict[str, dict[str, float]] = emp["strata"]
        role_specs: dict[str, dict[str, Any]] = emp["roles"]
        linear_shape = tuple(i / 19.0 for i in range(20))
        strict = self.rating_mode == "strict"
        pos_blank = self.rating_mode == "positional_blank"
        role_blank = self.rating_mode == "role_blank"

        # Strict / blank modes disable empirical role-tilt guesses; Empirical scales by role_share.
        out_mult = 0.0 if (strict or pos_blank or role_blank) else max(0.0, min(2.0, self.role_share / 0.33))
        gk_mult = 0.0 if (strict or pos_blank or role_blank) else max(0.0, min(3.0, self.gk_role_share / 0.20))

        out_syn_defs = self._synergy_defs_for_pool(False)
        gk_syn_defs = self._synergy_defs_for_pool(True)

        compiled: dict[str, RolePlan] = {}
        for role in self.valid_roles:
            is_gk = role in self.gk_roles
            spec = role_specs[role]
            group_key = STRATUM_TO_GROUP.get(spec["stratum"], spec["stratum"])
            base_map = dict(strata[spec["stratum"]])
            mods: dict[str, float] = dict(spec.get("mods", {}))
            role_mod_overrides = self.custom_role_mods.get(role)
            if role_mod_overrides:
                for m_attr, m_val in role_mod_overrides.items():
                    if abs(m_val) < 1e-6:
                        mods.pop(m_attr, None)
                    else:
                        mods[m_attr] = m_val
            share_mult = gk_mult if is_gk else out_mult
            ref_floor = 40.0 if is_gk else 35.0
            curves = gk_curves if is_gk else out_curves
            syn_defs = gk_syn_defs if is_gk else out_syn_defs

            standalone_weights: dict[str, float] | None = None
            is_positional_eval = False
            if role_blank:
                # Role-Only Blank: every role starts at 0 and uses 100% ONLY its own custom_role_weights.
                standalone_weights = self.custom_role_weights.get(role) or {}
                weights = {k: v for k, v in standalone_weights.items() if abs(v) >= 1e-6}
                custom_overrides = weights
            elif pos_blank:
                # Positional Blank: every position group starts at 0 and uses 100% ONLY its own custom_weights.
                is_positional_eval = True
                pw_map = self.custom_weights.get(group_key) or {}
                weights = {k: v for k, v in pw_map.items() if abs(v) >= 1e-6}
                custom_overrides = weights
            elif (sw_opt := self.custom_role_weights.get(role)) is not None:
                # Standalone role-only weights: uses ONLY this role's direct custom weights (1:1),
                # ignoring Position Group base weights, built-in role tilts, and Outfield/GK Role Share.
                standalone_weights = sw_opt
                weights = {k: v for k, v in standalone_weights.items() if abs(v) >= 1e-6}
                custom_overrides = weights
            else:
                is_positional_eval = strict
                weights = dict(base_map)
                if strict and not is_gk:
                    for drop in STRICT_DROP_OUTFIELD:
                        weights.pop(drop, None)
                    for drop in STRICT_STRATUM_DROPS.get(spec["stratum"], ()):
                        weights.pop(drop, None)
                custom_overrides = self.custom_weights.get(group_key)
                if custom_overrides:
                    for c_attr, c_val in custom_overrides.items():
                        if abs(c_val) < 1e-6:
                            weights.pop(c_attr, None)
                        else:
                            weights[c_attr] = c_val
                if share_mult > 0.0:
                    for attr, mod in mods.items():
                        if attr == POS_FAMILIARITY_ATTR:
                            continue
                        if attr in HIDDEN_EMPIRICAL_ATTRS and not self.include_hidden_hg and not (custom_overrides and attr in custom_overrides):
                            continue
                        cur = weights.get(attr, 0.0)
                        allow_neg = bool(
                            (role_mod_overrides and attr in role_mod_overrides)
                            or cur < 0.0
                        )
                        delta = float(mod) * max(abs(cur), ref_floor) * share_mult
                        nxt = cur + delta
                        weights[attr] = nxt if allow_neg else max(0.0, nxt)

            pos_mask = (
                GROUP_POS_MASKS.get(group_key, self.role_pos_masks.get(role, 0))
                if is_positional_eval
                else self.role_pos_masks.get(role, GROUP_POS_MASKS.get(group_key, 0))
            )

            # Position Familiarity is resolved cleanly via the precedence chain (not via tilt scaling).
            weights.pop(POS_FAMILIARITY_ATTR, None)
            fam_w = self._effective_pos_familiarity_weight(
                role,
                group_key,
                is_positional_eval=is_positional_eval,
                standalone_weights=standalone_weights,
            )

            attr_map: dict[str, tuple[float, list[float]]] = {}
            prof_item: tuple[float, tuple[float, ...]] | None = None
            sport_item: tuple[float, tuple[float, ...]] | None = None
            weak_foot_item: tuple[float, tuple[float, ...]] | None = None
            pos_fam_item: tuple[int, float, tuple[float, ...]] | None = None
            synergies_list: list[tuple[float, tuple[float, ...] | None, tuple[tuple[int, int, int, tuple[float, ...]], ...]]] = []
            denom = 0.0
            opt_syn_w = 0.0

            if abs(fam_w) >= 1e-6 and pos_mask:
                fam_shape = curves.get(POS_FAMILIARITY_ATTR, linear_shape)
                aw_f = abs(fam_w)
                fam_contribs = [aw_f * fam_shape[x] for x in range(20)] if fam_w > 0.0 else [aw_f * (1.0 - fam_shape[x]) for x in range(20)]
                fam_table = (0.0,) + tuple(max(0.0, min(aw_f, c)) for c in fam_contribs)
                pos_fam_item = (pos_mask, aw_f, fam_table)
                denom += aw_f

            for attr, w in weights.items():
                if abs(w) < 1e-6:
                    continue
                if attr in HIDDEN_EMPIRICAL_ATTRS and not self.include_hidden_hg and not (custom_overrides and attr in custom_overrides):
                    continue
                if attr in syn_defs:
                    built = self._compile_synergy_item(
                        attr, syn_defs[attr], w, curves, out_curves, linear_shape, pos_mask, is_gk
                    )
                    if built is not None:
                        syn_item, uses_opt = built
                        synergies_list.append(syn_item)
                        aw_s = abs(w)
                        denom += aw_s
                        if uses_opt:
                            opt_syn_w += aw_s
                    continue
                shape = curves.get(attr, linear_shape)
                aw = abs(w)
                contribs = [aw * shape[x] for x in range(20)] if w > 0.0 else [aw * (1.0 - shape[x]) for x in range(20)]
                table = (0.0,) + tuple(max(0.0, min(aw, c)) for c in contribs)
                if attr == "Professionalism":
                    prof_item = (aw, table)
                    denom += aw
                    continue
                if attr == "Sportsmanship":
                    sport_item = (aw, table)
                    denom += aw
                    continue
                if attr == "Weak Foot":
                    weak_foot_item = (aw, table)
                    denom += aw
                    continue
                if attr in ATTR_INDEX:
                    attr_map[attr] = (aw, contribs)
                    denom += aw

            plan_attrs = tuple(
                AttributePlan(attr=a, weight=w, contributions=tuple(c))
                for a, (w, c) in attr_map.items()
            )
            vec_items = tuple(
                (
                    ATTR_INDEX[a],
                    w,
                    (0.0,) + tuple(max(0.0, min(w, float(val))) for val in c),
                )
                for a, (w, c) in attr_map.items()
                if a in ATTR_INDEX
            )
            # Optional extended attributes (Prof/Sport/WeakFoot/PosFam/optional synergies) are scored when known
            # so partial 50-attr/CSV dicts without them still pass coverage cleanly.
            optional_w = (
                (prof_item[0] if prof_item else 0.0)
                + (sport_item[0] if sport_item else 0.0)
                + (weak_foot_item[0] if weak_foot_item else 0.0)
                + (pos_fam_item[1] if pos_fam_item else 0.0)
                + opt_syn_w
            )
            core_denom = max(1e-9, denom - optional_w)
            compiled[role] = RolePlan(
                role=role,
                phase=self.role_phases[role],
                is_gk=is_gk,
                denominator=denom,
                min_coverage=MINIMUM_COVERAGE * core_denom - 1e-9,
                attributes=plan_attrs,
                vec_items=vec_items,
                prof_item=prof_item,
                sport_item=sport_item,
                weak_foot_item=weak_foot_item,
                pos_fam_item=pos_fam_item,
                synergies=tuple(synergies_list),
            )
        return compiled

    def _compile_legacy(self) -> dict[str, RolePlan]:
        # Precompute per-phase GK differences over the least-marked GK role (RatingSnapshot.cpp).
        gk_diffs: dict[str, dict[str, float]] = {}
        gk_max_diff = 0.0
        if self.gk_role_share > 0.0:
            marks: dict[str, dict[str, float]] = {}
            for role in self.gk_roles:
                rw = self.role_weights[role]
                m: dict[str, float] = {}
                for attr in rw.get("preferable", []):
                    if attr != "Eccentricity":
                        m[attr] = 1.0
                for attr in rw.get("key", []):
                    if attr != "Eccentricity":
                        m[attr] = ROLE_KEY_RATIO
                marks[role] = m

            for role in self.gk_roles:
                phase = self.role_phases[role]
                group = [r for r in self.gk_roles if self.role_phases[r] == phase]
                all_attrs = {a for r in group for a in marks[r]}
                diffs: dict[str, float] = {}
                diff_sum = 0.0
                for attr in all_attrs:
                    lowest = min(marks[other].get(attr, 0.0) for other in group)
                    delta = marks[role].get(attr, 0.0) - lowest
                    if delta > 0.0:
                        diffs[attr] = delta
                        diff_sum += delta
                gk_diffs[role] = diffs
                gk_max_diff = max(gk_max_diff, diff_sum)

        need_emp_roles = bool(
            abs(self.pos_familiarity_boost) >= 1e-6
            or self.custom_role_familiarity
            or self.custom_weights
            or self.custom_role_weights
            or self.custom_synergies
        )
        emp_roles = self._empirical_data.get("roles", {}) if need_emp_roles else {}
        linear_shape = tuple(i / 19.0 for i in range(20))
        legacy_out_curves: dict[str, tuple[float, ...]] = {
            a: tuple(self.custom_curves.get("outfield", {}).get(a, self.base_curves[a].shape))
            for a in ATTR_NAMES
        }
        for a, pts in self.custom_curves.get("outfield", {}).items():
            legacy_out_curves[a] = tuple(pts)
        legacy_gk_curves: dict[str, tuple[float, ...]] = {
            a: tuple(self.custom_curves.get("gk", {}).get(a, linear_shape))
            for a in ATTR_NAMES
        }
        for a, pts in self.custom_curves.get("gk", {}).items():
            legacy_gk_curves[a] = tuple(pts)
        out_syn_defs = self._synergy_defs_for_pool(False)
        gk_syn_defs = self._synergy_defs_for_pool(True)
        compiled: dict[str, RolePlan] = {}
        for role in self.valid_roles:
            is_gk = role in self.gk_roles
            rw = self.role_weights[role]
            key_set = set(rw.get("key", []))
            pref_set = set(rw.get("preferable", []))

            attr_map: dict[str, tuple[float, list[float]]] = {}
            denom = 0.0

            for attr in ATTR_NAMES:
                curve = RatingCurve.linear(GOALKEEPER_WEIGHTS.get(attr, 0.0)) if is_gk else self.base_curves[attr]
                factor = self.key_factor if attr in key_set else (self.preferable_factor if attr in pref_set else 1.0)
                total = curve.weight * factor
                if total == 0.0:
                    continue
                custom_shape = self.custom_curves.get("gk" if is_gk else "outfield", {}).get(attr)
                shape = tuple(custom_shape) if custom_shape is not None else curve.shape
                contribs = [total * shape[x] for x in range(20)]
                attr_map[attr] = (total, contribs)
                denom += total

            rs_eff = max(0.0, min(0.99, float(self.role_share)))
            if not is_gk and rs_eff > 0.0 and denom > 0.0:
                key_list = [a for a in rw.get("key", []) if a not in GK_ATTR_NAMES]
                key_seen = set(key_list)
                pref_list = [a for a in rw.get("preferable", []) if a not in GK_ATTR_NAMES and a not in key_seen]
                units = ROLE_KEY_RATIO * len(key_list) + len(pref_list)
                if units > 0.0:
                    extra_total = (rs_eff / (1.0 - rs_eff)) * denom
                    unit = extra_total / units
                    for attr in key_list:
                        self._add_linear(attr_map, attr, ROLE_KEY_RATIO * unit)
                        denom += ROLE_KEY_RATIO * unit
                    for attr in pref_list:
                        self._add_linear(attr_map, attr, unit)
                        denom += unit

            gk_rs_eff = max(0.0, min(0.99, float(self.gk_role_share)))
            if is_gk and gk_rs_eff > 0.0 and gk_max_diff > 0.0 and denom > 0.0:
                diffs = gk_diffs.get(role, {})
                unit = (gk_rs_eff / (1.0 - gk_rs_eff)) * denom / gk_max_diff
                for attr, delta in diffs.items():
                    w = unit * delta
                    self._add_linear(attr_map, attr, w)
                    denom += w

            pos_fam_item: tuple[int, float, tuple[float, ...]] | None = None
            synergies_list: list[tuple[float, tuple[float, ...] | None, tuple[tuple[int, int, int, tuple[float, ...]], ...]]] = []
            core_denom = denom
            if emp_roles:
                st_key = str((emp_roles.get(role) or {}).get("stratum", ""))
                gkey = STRATUM_TO_GROUP.get(st_key, st_key)
                standalone_w = self.custom_role_weights.get(role)
                fam_w = self._effective_pos_familiarity_weight(
                    role, gkey, is_positional_eval=False, standalone_weights=standalone_w
                )
                pos_mask = self.role_pos_masks.get(role, GROUP_POS_MASKS.get(gkey, 0))
                if abs(fam_w) >= 1e-6 and pos_mask:
                    pool_k = "gk" if is_gk else "outfield"
                    fam_shape = tuple(self.custom_curves.get(pool_k, {}).get(POS_FAMILIARITY_ATTR, linear_shape))
                    aw_f = abs(fam_w)
                    fam_contribs = [aw_f * fam_shape[x] for x in range(20)] if fam_w > 0.0 else [aw_f * (1.0 - fam_shape[x]) for x in range(20)]
                    fam_table = (0.0,) + tuple(max(0.0, min(aw_f, c)) for c in fam_contribs)
                    pos_fam_item = (pos_mask, aw_f, fam_table)
                    denom += aw_f

                # Also honor PacAccSynergy and user-defined custom synergies when weighted for this role/group
                syn_defs = gk_syn_defs if is_gk else out_syn_defs
                curves = legacy_gk_curves if is_gk else legacy_out_curves
                syn_weights_src = standalone_w if standalone_w is not None else (self.custom_weights.get(gkey) or {})
                for syn_name, syn_attrs in syn_defs.items():
                    sw_v = float(syn_weights_src.get(syn_name, 0.0))
                    if abs(sw_v) < 1e-6:
                        continue
                    built = self._compile_synergy_item(
                        syn_name, syn_attrs, sw_v, curves, legacy_out_curves, linear_shape, pos_mask, is_gk
                    )
                    if built is not None:
                        syn_item, uses_opt = built
                        synergies_list.append(syn_item)
                        aw_s = abs(sw_v)
                        denom += aw_s
                        if not uses_opt:
                            core_denom += aw_s

            plan_attrs = tuple(
                AttributePlan(attr=a, weight=w, contributions=tuple(c))
                for a, (w, c) in attr_map.items()
            )
            vec_items = tuple(
                (
                    ATTR_INDEX[a],
                    w,
                    (0.0,) + tuple(max(0.0, min(w, float(val))) for val in c),
                )
                for a, (w, c) in attr_map.items()
                if a in ATTR_INDEX
            )
            compiled[role] = RolePlan(
                role=role,
                phase=self.role_phases[role],
                is_gk=is_gk,
                denominator=denom,
                min_coverage=MINIMUM_COVERAGE * max(1e-9, core_denom) - 1e-9,
                attributes=plan_attrs,
                vec_items=vec_items,
                pos_fam_item=pos_fam_item,
                synergies=tuple(synergies_list),
            )
        return compiled

    def position_weights_metadata(self) -> dict[str, Any]:
        """Return default and effective weights for all 10 canonical position groups for the Settings editor."""
        emp = self._empirical_data
        strata = emp["strata"]
        strict = self.rating_mode == "strict"
        pos_blank = self.rating_mode == "positional_blank"
        groups_out: list[dict[str, Any]] = []
        for group_id, label, stratum_key, is_gk in CANONICAL_POSITION_GROUPS:
            if pos_blank:
                defaults = {}
            else:
                base = dict(strata[stratum_key])
                if strict and not is_gk:
                    for drop in STRICT_DROP_OUTFIELD:
                        base.pop(drop, None)
                    for drop in STRICT_STRATUM_DROPS.get(stratum_key, ()):
                        base.pop(drop, None)
                if not self.include_hidden_hg:
                    for h in HIDDEN_EMPIRICAL_ATTRS:
                        base.pop(h, None)
                defaults = {k: round(float(v), 4) for k, v in base.items() if abs(float(v)) >= 1e-6}
            effective = dict(defaults)
            overrides = self.custom_weights.get(group_id, {})
            for k, v in overrides.items():
                if abs(v) < 1e-6:
                    effective.pop(k, None)
                else:
                    effective[k] = round(float(v), 4)
            groups_out.append({
                "id": group_id,
                "label": label,
                "is_gk": is_gk,
                "defaults": defaults,
                "effective": effective,
                "overrides": dict(overrides),
            })
        out_syn_names = [s["name"] for s in self.custom_synergies if s.get("pool") in ("outfield", "both")]
        gk_syn_names = [s["name"] for s in self.custom_synergies if s.get("pool") in ("gk", "both")]
        syn_formulas: dict[str, list[str]] = {"PacAccSynergy": ["Pace", "Acceleration"]}
        for s in self.custom_synergies:
            syn_formulas[s["name"]] = list(s["attrs"])
        return {
            "groups": groups_out,
            "outfield_attrs": list(CUSTOMIZABLE_OUTFIELD_ATTRS) + out_syn_names,
            "gk_attrs": list(CUSTOMIZABLE_GK_ATTRS) + gk_syn_names,
            "synergy_formulas": syn_formulas,
        }

    def attribute_curves_metadata(self) -> dict[str, Any]:
        """Return default and effective 20-point [0..1] response curves for outfield & GK attributes (including synergies & extras)."""
        emp = self._empirical_data
        linear = [round(i / 19.0, 6) for i in range(20)]
        out_syn_names = [s["name"] for s in self.custom_synergies if s.get("pool") in ("outfield", "both")]
        gk_syn_names = [s["name"] for s in self.custom_synergies if s.get("pool") in ("gk", "both")]
        syn_formulas: dict[str, list[str]] = {"PacAccSynergy": ["Pace", "Acceleration"]}
        for s in self.custom_synergies:
            syn_formulas[s["name"]] = list(s["attrs"])
        result: dict[str, Any] = {}
        for pool, src_key, attr_list in (
            ("outfield", "outfield_curves", list(CUSTOMIZABLE_OUTFIELD_ATTRS) + out_syn_names),
            ("gk", "gk_curves", list(CUSTOMIZABLE_GK_ATTRS) + gk_syn_names),
        ):
            src = emp.get(src_key, {})
            overrides = self.custom_curves.get(pool, {})
            defaults: dict[str, list[float]] = {}
            effective: dict[str, list[float]] = {}
            for attr in attr_list:
                raw = src.get(attr)
                def_pts = [round(float(v), 6) for v in raw] if isinstance(raw, list) and len(raw) == 20 else list(linear)
                defaults[attr] = def_pts
                effective[attr] = list(overrides[attr]) if attr in overrides else list(def_pts)
            result[pool] = {
                "attrs": list(attr_list),
                "defaults": defaults,
                "effective": effective,
                "overrides": {k: list(v) for k, v in overrides.items()},
                "synergy_formulas": syn_formulas,
            }
        return result

    def role_mods_metadata(self) -> dict[str, Any]:
        """Return default and effective per-role attribute tilt modifiers and standalone weights ordered by canonical position."""
        emp = self._empirical_data
        strata = emp.get("strata", {})
        role_specs: dict[str, dict[str, Any]] = emp.get("roles", {})
        pos_order = {gid: idx for idx, (gid, _lbl, _sk, _gk) in enumerate(CANONICAL_POSITION_GROUPS)}
        role_blank = self.rating_mode == "role_blank"
        strict = self.rating_mode == "strict"
        roles_out: list[dict[str, Any]] = []
        for role in self.valid_roles:
            is_gk = role in self.gk_roles
            spec = role_specs.get(role, {})
            defaults = (
                {}
                if role_blank
                else {
                    k: round(float(v), 4)
                    for k, v in spec.get("mods", {}).items()
                    if abs(float(v)) >= 1e-6 and (self.include_hidden_hg or k not in HIDDEN_EMPIRICAL_ATTRS)
                }
            )
            overrides = {} if role_blank else self.custom_role_mods.get(role, {})
            effective = dict(defaults)
            for k, v in overrides.items():
                if abs(v) < 1e-6:
                    effective.pop(k, None)
                else:
                    effective[k] = round(float(v), 4)
            stratum_key = str(spec.get("stratum", ""))
            stratum_grp = STRATUM_TO_GROUP.get(stratum_key, stratum_key)
            # Compute starting direct weights (stratum base + 1:1 default tilts) for pre-filling standalone mode
            if role_blank:
                base_w: dict[str, float] = {}
            else:
                raw_stratum = dict(strata.get(stratum_key, {}))
                if strict and not is_gk:
                    for drop in STRICT_DROP_OUTFIELD:
                        raw_stratum.pop(drop, None)
                    for drop in STRICT_STRATUM_DROPS.get(stratum_key, ()):
                        raw_stratum.pop(drop, None)
                if not self.include_hidden_hg:
                    for h in HIDDEN_EMPIRICAL_ATTRS:
                        raw_stratum.pop(h, None)
                base_w = {k: round(float(v), 1) for k, v in raw_stratum.items() if abs(float(v)) >= 1e-6}
                ref_floor = 40.0 if is_gk else 35.0
                for attr, mod in defaults.items():
                    if not self.include_hidden_hg and attr in HIDDEN_EMPIRICAL_ATTRS:
                        continue
                    cur = base_w.get(attr, 0.0)
                    nxt = max(0.0, cur + float(mod) * max(abs(cur), ref_floor))
                    if nxt >= 1e-6:
                        base_w[attr] = round(nxt, 1)
                    else:
                        base_w.pop(attr, None)
            is_standalone = role_blank or (role in self.custom_role_weights)
            roles_out.append({
                "id": role,
                "name": self.role_display.get(role, role),
                "phase": self.role_phases.get(role, "ip"),
                "stratum": stratum_grp,
                "is_gk": is_gk,
                "defaults": defaults,
                "effective": effective,
                "overrides": dict(overrides),
                "base_weights": base_w,
                "standalone": is_standalone,
                "standalone_weights": dict(self.custom_role_weights.get(role, {})),
            })
        roles_out.sort(key=lambda r: (pos_order.get(r["stratum"], 99), 0 if r["phase"] == "ip" else 1, r["name"].lower(), r["id"]))
        out_syn_names = [s["name"] for s in self.custom_synergies if s.get("pool") in ("outfield", "both")]
        gk_syn_names = [s["name"] for s in self.custom_synergies if s.get("pool") in ("gk", "both")]
        syn_formulas: dict[str, list[str]] = {"PacAccSynergy": ["Pace", "Acceleration"]}
        for s in self.custom_synergies:
            syn_formulas[s["name"]] = list(s["attrs"])
        return {
            "roles": roles_out,
            "outfield_attrs": list(CUSTOMIZABLE_OUTFIELD_ATTRS) + out_syn_names,
            "gk_attrs": list(CUSTOMIZABLE_GK_ATTRS) + gk_syn_names,
            "synergy_formulas": syn_formulas,
        }

    @staticmethod
    def _add_linear(attr_map: dict[str, tuple[float, list[float]]], attr: str, weight: float) -> None:
        if attr in attr_map:
            old_w, contribs = attr_map[attr]
            for x in range(20):
                contribs[x] += weight * (x / 19.0)
            attr_map[attr] = (old_w + weight, contribs)
        else:
            attr_map[attr] = (weight, [weight * (x / 19.0) for x in range(20)])

    @staticmethod
    def _plan_to_spec(plan: RolePlan) -> tuple[Any, ...]:
        prof = (VEC_IDX_PROF, plan.prof_item[0], plan.prof_item[1]) if plan.prof_item is not None else None
        sport = (VEC_IDX_SPORT, plan.sport_item[0], plan.sport_item[1]) if plan.sport_item is not None else None
        wf = (
            (VEC_IDX_LEFT_FOOT, VEC_IDX_RIGHT_FOOT, plan.weak_foot_item[0], plan.weak_foot_item[1])
            if plan.weak_foot_item is not None
            else None
        )
        return (
            plan.vec_items,
            plan.synergies,
            prof,
            sport,
            wf,
            plan.pos_fam_item,
            plan.denominator,
            plan.min_coverage,
        )

    @cached_property
    def _compiled_bundle(self) -> tuple[Any, ...]:
        """Deduplicate identical compiled RolePlans (79 -> 10 in strict mode) and compile fast kernels."""
        unique_specs: list[tuple[Any, ...]] = []
        spec_to_idx: dict[tuple[Any, ...], int] = {}
        role_to_plan_idx: dict[str, int] = {}
        role_to_idx: dict[str, int] = {r: i for i, r in enumerate(self.valid_roles)}
        for role in self.valid_roles:
            spec = self._plan_to_spec(self.plans[role])
            pidx = spec_to_idx.get(spec)
            if pidx is None:
                pidx = len(unique_specs)
                spec_to_idx[spec] = pidx
                unique_specs.append(spec)
            role_to_plan_idx[role] = pidx

        specs_tuple = tuple(unique_specs)
        plan_fns = tuple(compile_plan_offset_eval(sp) for sp in specs_tuple)
        role_fns = {role: plan_fns[pidx] for role, pidx in role_to_plan_idx.items()}

        pos_nat_ip: list[tuple[tuple[int, int], ...]] = []
        pos_nat_oop: list[tuple[tuple[int, int], ...]] = []
        for label in _POS_LABELS:
            mapped = self.position_to_roles.get(label, ())
            # Preserve exact valid_roles canonical tie-break order.
            ip_list = sorted(
                ((role_to_idx[r], role_to_plan_idx[r]) for r in mapped if r in role_to_idx and self.role_phases[r] == "ip"),
                key=lambda x: x[0],
            )
            oop_list = sorted(
                ((role_to_idx[r], role_to_plan_idx[r]) for r in mapped if r in role_to_idx and self.role_phases[r] == "oop"),
                key=lambda x: x[0],
            )
            pos_nat_ip.append(tuple(ip_list))
            pos_nat_oop.append(tuple(oop_list))

        gk_pure_ip = tuple(
            (role_to_idx[r], role_to_plan_idx[r])
            for r in self.valid_roles
            if r in self.gk_roles and self.role_phases[r] == "ip"
        )
        gk_pure_oop = tuple(
            (role_to_idx[r], role_to_plan_idx[r])
            for r in self.valid_roles
            if r in self.gk_roles and self.role_phases[r] == "oop"
        )
        out_pure_ip = tuple(
            (role_to_idx[r], role_to_plan_idx[r])
            for r in self.valid_roles
            if r not in self.gk_roles and self.role_phases[r] == "ip"
        )
        out_pure_oop = tuple(
            (role_to_idx[r], role_to_plan_idx[r])
            for r in self.valid_roles
            if r not in self.gk_roles and self.role_phases[r] == "oop"
        )
        summary_dispatch = (
            specs_tuple,
            tuple(pos_nat_ip),
            tuple(pos_nat_oop),
            gk_pure_ip,
            gk_pure_oop,
            out_pure_ip,
            out_pure_oop,
        )
        return (specs_tuple, role_to_plan_idx, plan_fns, role_fns, summary_dispatch)

    @property
    def plan_specs(self) -> tuple[tuple[Any, ...], ...]:
        return self._compiled_bundle[0]

    @property
    def role_to_plan_idx(self) -> dict[str, int]:
        return self._compiled_bundle[1]

    @property
    def summary_dispatch(self) -> tuple[Any, ...]:
        return self._compiled_bundle[4]

    def evaluate_vec(
        self,
        vec: tuple[int, ...] | bytes,
        role: str,
        pos_tuple: tuple[int, ...] | bytes | None = None,
    ) -> float | None:
        """Fast integer-indexed role evaluation equivalent to evaluate_dict for 0..20 saves."""
        fn = self._compiled_bundle[3].get(role)
        if fn is None:
            return None
        if len(vec) >= ATTR_VEC_LEN:
            dense = (0 not in vec) if (isinstance(vec, (bytes, bytearray)) and len(vec) == ATTR_VEC_LEN) else (0 not in vec[:ATTR_VEC_LEN])
            val = fn(vec, 0, 1 if dense else 0, pos_tuple, 0)
            return None if val < 0.0 else val
        plan = self.plans.get(role)
        if plan is None or plan.denominator <= 0.0:
            return None
        absolute = 0.0
        known = 0.0
        n_vec = len(vec)
        for idx, weight, table in plan.vec_items:
            if idx < n_vec:
                v = vec[idx]
                if v > 0:
                    absolute += table[20 if v > 20 else v]
                    known += weight
        if plan.prof_item is not None and VEC_IDX_PROF < n_vec:
            vp = vec[VEC_IDX_PROF]
            if vp > 0:
                absolute += plan.prof_item[1][20 if vp > 20 else vp]
                known += plan.prof_item[0]
        if plan.sport_item is not None and VEC_IDX_SPORT < n_vec:
            vs = vec[VEC_IDX_SPORT]
            if vs > 0:
                absolute += plan.sport_item[1][20 if vs > 20 else vs]
                known += plan.sport_item[0]
        if plan.weak_foot_item is not None and VEC_IDX_RIGHT_FOOT < n_vec:
            lf = vec[VEC_IDX_LEFT_FOOT]
            rf = vec[VEC_IDX_RIGHT_FOOT]
            if lf > 0 and rf > 0:
                wf = lf if lf < rf else rf
                absolute += plan.weak_foot_item[1][20 if wf > 20 else wf]
                known += plan.weak_foot_item[0]
        if plan.pos_fam_item is not None and pos_tuple is not None:
            pmask, wf_w, pf_tbl = plan.pos_fam_item
            fam = _max_pos_for_mask(pos_tuple, pmask)
            if fam > 0:
                absolute += pf_tbl[20 if fam > 20 else fam]
                known += wf_w
        for w_syn, out_curve, terms in plan.synergies:
            prod = 1.0
            ok = True
            for kind, idx, pmask, s21 in terms:
                if kind == 0:
                    v = vec[idx] if idx < n_vec else 0
                elif kind == 1:
                    if VEC_IDX_RIGHT_FOOT < n_vec:
                        lf = vec[VEC_IDX_LEFT_FOOT]
                        rf = vec[VEC_IDX_RIGHT_FOOT]
                        v = (lf if lf < rf else rf) if (lf > 0 and rf > 0) else 0
                    else:
                        v = 0
                else:
                    v = _max_pos_for_mask(pos_tuple, pmask)
                if v <= 0:
                    ok = False
                    break
                prod *= s21[20 if v > 20 else v]
            if ok:
                if out_curve is not None:
                    prod = _eval_curve_interp20(out_curve, prod)
                if w_syn >= 0.0:
                    absolute += w_syn * prod
                    known += w_syn
                else:
                    aw_syn = -w_syn
                    absolute += aw_syn * (1.0 - prod)
                    known += aw_syn
        if known <= 0.0 or known < plan.min_coverage:
            return None
        val = (absolute / known) * 100.0
        return 100.0 if val >= 100.0 else (0.0 if val <= 0.0 else val)

    @staticmethod
    def _clamp_1_20(raw: Any) -> int:
        v = int(raw or 0)
        return 20 if v > 20 else (v if v > 0 else 0)

    @classmethod
    def player_attr_vec(cls, player: Any) -> tuple[int, ...]:
        """Extract 50 canonical attributes + 4 empirical slots (Prof, Sport, LFoot, RFoot)."""
        attrs = player.attributes
        pers = player.personality
        clamp = cls._clamp_1_20
        if attrs is not None:
            try:
                raw49 = _ATTR_49_GETTER(attrs)
                vals = [20 if (v := int(x or 0)) > 20 else (v if v > 0 else 0) for x in raw49]
            except AttributeError:
                vals = [clamp(getattr(attrs, f, 0)) for f in _ATTR_49_FIELDS]
        else:
            vals = [0] * 49
        if pers is not None:
            try:
                p_pres, p_prof, p_sport = _PERS_3_GETTER(pers)
                vals.append(clamp(p_pres))
                vals.append(clamp(p_prof))
                vals.append(clamp(p_sport))
            except AttributeError:
                vals.append(clamp(getattr(pers, "pressure", 0)))
                vals.append(clamp(getattr(pers, "professionalism", 0)))
                vals.append(clamp(getattr(pers, "sportsmanship", 0)))
        else:
            vals.extend((0, 0, 0))
        vals.append(clamp(getattr(player, "left_foot", 0)))
        vals.append(clamp(getattr(player, "right_foot", 0)))
        return tuple(vals)

    @staticmethod
    def player_pos_tuple(player: Any) -> tuple[int, ...]:
        """Extract all 14 canonical FM27 position ratings in POSITION_TO_FMSAVE order."""
        pos = player.positions
        if pos is None:
            return (0,) * 14
        try:
            return tuple(int(x or 0) for x in _POS_GETTER(pos))
        except AttributeError:
            return tuple(int(getattr(pos, field, 0) or 0) for _, field in POSITION_TO_FMSAVE)

    @staticmethod
    def position_info(pos_tuple, min_position_rating):
        positions = [
            label
            for label, rating in zip(_POS_LABELS, pos_tuple)
            if rating >= min_position_rating
        ]
        gk = "GK" in positions or (not positions and bool(pos_tuple) and pos_tuple[0] >= 15)
        return positions, gk, any(pos != "GK" for pos in positions)

    def evaluate_player_vec(
        self,
        vec: tuple[int, ...] | bytes,
        pos_tuple: tuple[int, ...] | bytes,
        min_position_rating: int = 15,
        *,
        include_pure: bool = True,
        include_all_roles: bool = True,
        summaries: set[str] | None = None,
    ) -> dict[str, Any]:
        """Compute requested best/all roles using deduplicated unique compiled plans (7.9x faster in strict mode)."""
        positions, is_gk_player, has_outfield = self.position_info(pos_tuple, min_position_rating)
        natural_roles: set[str] = set()
        for pos in positions:
            natural_roles.update(self.position_to_roles.get(pos, ()))

        specs, role_to_plan_idx, _, _, _ = self._compiled_bundle
        n_plans = len(specs)
        plan_scores: list[float] = [-2.0] * n_plans

        all_scores: dict[str, float] = {}
        best_natural: dict[str, tuple[str, float]] = {}
        best_pure: dict[str, tuple[str, float]] = {}
        if summaries is None:
            summaries = {"best_ip", "best_oop", "pure_ip", "pure_oop"}
        natural_phases = {key[5:] for key in summaries if key.startswith("best_")}
        pure_phases = {key[5:] for key in summaries if key.startswith("pure_")}
        role_phases = self.role_phases
        gk_roles = self.gk_roles
        eval_vec = self.evaluate_vec

        for role in self.valid_roles:
            phase = role_phases[role]
            natural = phase in natural_phases and role in natural_roles
            pure = include_pure and phase in pure_phases and (
                is_gk_player if role in gk_roles else (has_outfield or not is_gk_player)
            )
            if not (include_all_roles or natural or pure):
                continue
            pidx = role_to_plan_idx[role]
            score = plan_scores[pidx]
            if score == -2.0:
                raw_opt = eval_vec(vec, role, pos_tuple)
                score = round(raw_opt, 2) if raw_opt is not None else -1.0
                plan_scores[pidx] = score
            if score < 0.0:
                continue
            all_scores[role] = score
            if natural and (phase not in best_natural or score > best_natural[phase][1]):
                best_natural[phase] = (role, score)
            if pure and (phase not in best_pure or score > best_pure[phase][1]):
                best_pure[phase] = (role, score)

        return {
            "positions": positions,
            "is_gk": is_gk_player and not has_outfield,
            "all_scores": all_scores,
            "best_natural_ip": best_natural.get("ip"),
            "best_natural_oop": best_natural.get("oop"),
            "best_pure_ip": best_pure.get("ip"),
            "best_pure_oop": best_pure.get("oop"),
        }

    @staticmethod
    def _range_mean(raw: int | tuple[int, int] | None, table: tuple[float, ...]) -> tuple[float, bool]:
        if raw is None:
            return 0.0, False
        lo, hi = raw if isinstance(raw, tuple) else (raw, raw)
        lo_i = int(lo or 0)
        hi_i = int(hi or 0)
        if lo_i <= 0 and hi_i <= 0:
            return 0.0, False
        lo_i = max(1, min(20, lo_i))
        hi_i = max(lo_i, min(20, hi_i))
        span = hi_i - lo_i + 1
        return sum(table[x] for x in range(lo_i, hi_i + 1)) / span, True

    def evaluate_dict(
        self,
        attr_values: dict[str, int | tuple[int, int]],
        role: str,
        pos_tuple: tuple[int, ...] | bytes | None = None,
    ) -> float | None:
        """Evaluate a role score (0..100) from exact values or (lo, hi) ranges."""
        plan = self.plans.get(role)
        if plan is None or plan.denominator <= 0.0:
            return None
        absolute = 0.0
        known = 0.0
        for item in plan.attributes:
            raw = attr_values.get(item.attr, 0)
            if raw is None:
                continue
            lo, hi = raw if isinstance(raw, tuple) else (raw, raw)
            lo_i = int(lo or 0)
            hi_i = int(hi or 0)
            if lo_i <= 0 and hi_i <= 0:
                continue
            lo_i = max(1, min(20, lo_i))
            hi_i = max(lo_i, min(20, hi_i))
            span = hi_i - lo_i + 1
            mean = sum(item.contributions[x - 1] for x in range(lo_i, hi_i + 1)) / span
            absolute += max(0.0, min(item.weight, mean))
            known += item.weight

        if plan.pos_fam_item is not None:
            pmask, pf_w, pf_tbl = plan.pos_fam_item
            fam_raw: int | tuple[int, int] = (
                _max_pos_for_mask(pos_tuple, pmask)
                if pos_tuple is not None
                else attr_values.get(POS_FAMILIARITY_ATTR, 0)
            )
            m, ok = self._range_mean(fam_raw, pf_tbl)
            if ok:
                absolute += m
                known += pf_w

        for w_syn, out_curve, terms in plan.synergies:
            prod = 1.0
            all_ok = True
            for kind, idx, pmask, s21 in terms:
                if kind == 0:
                    if idx < len(ATTR_LIST):
                        raw_v = attr_values.get(ATTR_LIST[idx], 0)
                    elif idx == VEC_IDX_PROF:
                        raw_v = attr_values.get("Professionalism", 0)
                    elif idx == VEC_IDX_SPORT:
                        raw_v = attr_values.get("Sportsmanship", 0)
                    else:
                        raw_v = 0
                elif kind == 1:
                    wf_raw = attr_values.get("Weak Foot", 0)
                    if wf_raw:
                        raw_v = wf_raw
                    else:
                        lf = attr_values.get("Left Foot", 0)
                        rf = attr_values.get("Right Foot", 0)
                        raw_v = min(int(lf), int(rf)) if (lf and rf and not isinstance(lf, tuple) and not isinstance(rf, tuple)) else 0
                else:
                    raw_v = (
                        _max_pos_for_mask(pos_tuple, pmask)
                        if pos_tuple is not None
                        else attr_values.get(POS_FAMILIARITY_ATTR, 0)
                    )
                mv, ok_v = self._range_mean(raw_v, s21)
                if not ok_v:
                    all_ok = False
                    break
                prod *= mv
            if all_ok:
                if out_curve is not None:
                    prod = _eval_curve_interp20(out_curve, prod)
                if w_syn >= 0.0:
                    absolute += w_syn * prod
                    known += w_syn
                else:
                    aw_syn = -w_syn
                    absolute += aw_syn * (1.0 - prod)
                    known += aw_syn

        if plan.prof_item is not None:
            m, ok = self._range_mean(attr_values.get("Professionalism", 0), plan.prof_item[1])
            if ok:
                absolute += m
                known += plan.prof_item[0]

        if plan.sport_item is not None:
            m, ok = self._range_mean(attr_values.get("Sportsmanship", 0), plan.sport_item[1])
            if ok:
                absolute += m
                known += plan.sport_item[0]

        if plan.weak_foot_item is not None:
            wf_raw = attr_values.get("Weak Foot", 0)
            if wf_raw:
                m, ok = self._range_mean(wf_raw, plan.weak_foot_item[1])
            else:
                lf = attr_values.get("Left Foot", 0)
                rf = attr_values.get("Right Foot", 0)
                if lf and rf and not isinstance(lf, tuple) and not isinstance(rf, tuple):
                    m, ok = self._range_mean(min(int(lf), int(rf)), plan.weak_foot_item[1])
                else:
                    m, ok = 0.0, False
            if ok:
                absolute += m
                known += plan.weak_foot_item[0]

        if known <= 0.0 or known < plan.min_coverage:
            return None
        return max(0.0, min(100.0, (absolute / known) * 100.0))

    @classmethod
    def player_attr_dict(cls, player: Any) -> dict[str, int]:
        """Extract all 50 mapped display attributes + optional empirical fields from an fmsave Player."""
        attrs = player.attributes
        pers = player.personality
        clamp = cls._clamp_1_20
        out: dict[str, int] = {}
        for name, (container_name, field_name) in ATTR_TO_FMSAVE.items():
            container = attrs if container_name == "attributes" else pers
            out[name] = clamp(getattr(container, field_name, 0)) if container is not None else 0
        if pers is not None:
            out["Professionalism"] = clamp(getattr(pers, "professionalism", 0))
            out["Sportsmanship"] = clamp(getattr(pers, "sportsmanship", 0))
        lf = clamp(getattr(player, "left_foot", 0))
        rf = clamp(getattr(player, "right_foot", 0))
        if lf and rf:
            out["Left Foot"] = lf
            out["Right Foot"] = rf
            out["Weak Foot"] = min(lf, rf)
        return out

    @staticmethod
    def player_positions(player: Any, min_rating: int = 15) -> list[str]:
        """Return canonical FM27 position names where player rating >= min_rating."""
        pos = player.positions
        return [
            label
            for label, field in POSITION_TO_FMSAVE
            if int(getattr(pos, field, 0) or 0) >= min_rating
        ]

    def evaluate_player(
        self,
        player: Any,
        min_position_rating: int = 15,
        *,
        include_pure: bool = True,
        include_all_roles: bool = True,
    ) -> dict[str, Any]:
        """Compute role scores plus best natural and pure-rating IP/OOP picks."""
        attr_vals = self.player_attr_dict(player)
        positions = self.player_positions(player, min_position_rating)
        gk_rating = int(getattr(player.positions, "gk", 0) or 0)
        is_gk_player = "GK" in positions or (not positions and gk_rating >= 15)
        has_outfield = any(p != "GK" for p in positions)
        pure_pool: set[str] | tuple[str, ...] | frozenset[str] = (
            self.gk_roles
            if (is_gk_player and not has_outfield)
            else (self.valid_roles if (is_gk_player and has_outfield) else self.outfield_roles)
        )

        natural_roles: set[str] = set()
        for pos in positions:
            natural_roles.update(self.position_to_roles.get(pos, ()))

        target_roles = (
            self.valid_roles
            if include_all_roles
            else (tuple(sorted(set(pure_pool) | natural_roles)) if include_pure else tuple(sorted(natural_roles)))
        )
        pos_tup = self.player_pos_tuple(player)
        all_scores: dict[str, float] = {}
        for role in target_roles:
            score = self.evaluate_dict(attr_vals, role, pos_tup)
            if score is not None:
                all_scores[role] = round(score, 2)

        def best_for(roles_subset: set[str] | tuple[str, ...] | frozenset[str], phase: str) -> tuple[str, float] | None:
            candidates = [
                (r, all_scores[r])
                for r in self.valid_roles
                if r in roles_subset and r in all_scores and self.role_phases.get(r) == phase
            ]
            if not candidates:
                return None
            return max(candidates, key=lambda item: item[1])

        return {
            "positions": positions,
            "is_gk": is_gk_player and not has_outfield,
            "all_scores": all_scores,
            "best_natural_ip": best_for(natural_roles, "ip"),
            "best_natural_oop": best_for(natural_roles, "oop"),
            "best_pure_ip": best_for(pure_pool, "ip") if include_pure else None,
            "best_pure_oop": best_for(pure_pool, "oop") if include_pure else None,
        }
