# language: Python 3.11+, file: logic/stats_engine.py, target: Lazy on-demand FM27 advanced match statistics aggregator, cohort benchmarking, percentile/min-max normalization, radar & per-90 analytics
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import math
import warnings

from dwrs import decode_pos_mask


@dataclass(frozen=True)
class StatDef:
    key: str
    label: str
    short: str
    group: str          # General, Attacking, Passing, Defending, Goalkeeping, Physical, Derived, Scouting
    fmt: str = "f2"     # int, f1, f2, pct, money, ca
    higher_is_better: bool = True
    is_per90: bool = False
    is_match_stat: bool = True


STAT_DEFS: tuple[StatDef, ...] = (
    # ── General ──
    StatDef("minutes", "Minutes Played", "Mins", "General", "int"),
    StatDef("apps", "Appearances", "Apps", "General", "int"),
    StatDef("starts", "Starts", "Starts", "General", "int"),
    StatDef("sub_apps", "Sub Appearances", "Sub", "General", "int"),
    StatDef("avg_rating", "Average Rating", "Avg R", "General", "f2"),
    StatDef("pom", "Player of the Match", "PoM", "General", "int"),
    StatDef("yellow_cards", "Yellow Cards", "YC", "General", "int", higher_is_better=False),
    StatDef("red_cards", "Red Cards", "RC", "General", "int", higher_is_better=False),
    StatDef("fouls_made", "Fouls Made", "Fls", "General", "int", higher_is_better=False),
    StatDef("fouls_against", "Fouls Won", "Fld", "General", "int"),
    StatDef("offsides", "Offsides", "Off", "General", "int", higher_is_better=False),
    # ── Attacking ──
    StatDef("goals", "Goals", "Gls", "Attacking", "int"),
    StatDef("goals_p90", "Goals per 90", "G/90", "Attacking", "f2", is_per90=True),
    StatDef("xg", "Expected Goals (xG)", "xG", "Attacking", "f2"),
    StatDef("xg_p90", "xG per 90", "xG/90", "Attacking", "f2", is_per90=True),
    StatDef("npxg_p90", "Non-Pen xG per 90", "npxG/90", "Attacking", "f2", is_per90=True),
    StatDef("xg_per_shot", "xG per Shot", "xG/Sh", "Attacking", "f2"),
    StatDef("shots_p90", "Shots per 90", "Sh/90", "Attacking", "f2", is_per90=True),
    StatDef("sot_p90", "Shots on Target per 90", "SoT/90", "Attacking", "f2", is_per90=True),
    StatDef("sot_pct", "Shots on Target %", "SoT%", "Attacking", "pct"),
    StatDef("conv_pct", "Conversion %", "Conv%", "Attacking", "pct"),
    StatDef("shots_out_box_p90", "Shots Outside Box per 90", "ShOB/90", "Attacking", "f2", is_per90=True),
    StatDef("assists", "Assists", "Ast", "Attacking", "int"),
    StatDef("assists_p90", "Assists per 90", "A/90", "Attacking", "f2", is_per90=True),
    StatDef("xa_p90", "xA per 90", "xA/90", "Attacking", "f2", is_per90=True),
    StatDef("ccc_p90", "Clear Cut Chances per 90", "CCC/90", "Attacking", "f2", is_per90=True),
    StatDef("dribbles_p90", "Dribbles per 90", "Drb/90", "Attacking", "f2", is_per90=True),
    # ── Passing ──
    StatDef("pass_att_p90", "Passes Attempted per 90", "PasA/90", "Passing", "f1", is_per90=True),
    StatDef("pass_comp_p90", "Passes Completed per 90", "PasC/90", "Passing", "f1", is_per90=True),
    StatDef("pass_pct", "Pass Completion %", "Pas%", "Passing", "pct"),
    StatDef("prog_pass_p90", "Progressive Passes per 90", "PrgP/90", "Passing", "f2", is_per90=True),
    StatDef("key_pass_p90", "Key Passes per 90", "KP/90", "Passing", "f2", is_per90=True),
    StatDef("op_key_pass_p90", "Open Play Key Passes per 90", "OPKP/90", "Passing", "f2", is_per90=True),
    StatDef("cross_att_p90", "Crosses Attempted per 90", "CrA/90", "Passing", "f2", is_per90=True),
    StatDef("cross_comp_p90", "Crosses Completed per 90", "CrC/90", "Passing", "f2", is_per90=True),
    StatDef("cross_pct", "Cross Completion %", "Cr%", "Passing", "pct"),
    StatDef("opc_att_p90", "Open Play Crosses Att per 90", "OPCA/90", "Passing", "f2", is_per90=True),
    StatDef("opc_comp_p90", "Open Play Crosses Comp per 90", "OPCC/90", "Passing", "f2", is_per90=True),
    StatDef("opc_pct", "Open Play Cross %", "OPC%", "Passing", "pct"),
    # ── Defending ──
    StatDef("tkl_att_p90", "Tackles Attempted per 90", "TklA/90", "Defending", "f2", is_per90=True),
    StatDef("tkl_comp_p90", "Tackles per 90", "Tkl/90", "Defending", "f2", is_per90=True),
    StatDef("tkl_pct", "Tackle Completion %", "Tkl%", "Defending", "pct"),
    StatDef("key_tkl_p90", "Key Tackles per 90", "KTkl/90", "Defending", "f2", is_per90=True),
    StatDef("interceptions_p90", "Interceptions per 90", "Int/90", "Defending", "f2", is_per90=True),
    StatDef("press_att_p90", "Pressures Attempted per 90", "PrsA/90", "Defending", "f2", is_per90=True),
    StatDef("press_comp_p90", "Pressures per 90", "Prs/90", "Defending", "f2", is_per90=True),
    StatDef("press_pct", "Press Completion %", "Prs%", "Defending", "pct"),
    StatDef("blocks_p90", "Blocks per 90", "Blk/90", "Defending", "f2", is_per90=True),
    StatDef("shots_blocked_p90", "Shots Blocked per 90", "ShB/90", "Defending", "f2", is_per90=True),
    StatDef("clearances_p90", "Clearances per 90", "Clr/90", "Defending", "f2", is_per90=True),
    StatDef("hdrs_att_p90", "Headers Attempted per 90", "HdrA/90", "Defending", "f2", is_per90=True),
    StatDef("hdrs_won_p90", "Headers Won per 90", "HdrW/90", "Defending", "f2", is_per90=True),
    StatDef("hdrs_pct", "Headers Won %", "Hdr%", "Defending", "pct"),
    StatDef("key_hdrs_p90", "Key Headers per 90", "KHdr/90", "Defending", "f2", is_per90=True),
    StatDef("poss_won_p90", "Possession Won per 90", "PosW/90", "Defending", "f2", is_per90=True),
    StatDef("poss_lost_p90", "Possession Lost per 90", "PosL/90", "Defending", "f2", higher_is_better=False, is_per90=True),
    StatDef("mistakes_goal", "Mistakes Leading to Goal", "Err", "Defending", "int", higher_is_better=False),
    # ── Goalkeeping ──
    StatDef("clean_sheets", "Clean Sheets", "CS", "Goalkeeping", "int"),
    StatDef("goals_allowed_p90", "Goals Allowed per 90", "GA/90", "Goalkeeping", "f2", higher_is_better=False, is_per90=True),
    StatDef("xg_prev_p90", "xG Prevented per 90", "xGP/90", "Goalkeeping", "f2", is_per90=True),
    StatDef("save_pct", "Save %", "Sv%", "Goalkeeping", "pct"),
    StatDef("saves_held", "Saves Held", "SvH", "Goalkeeping", "int"),
    StatDef("saves_parried", "Saves Parried", "SvP", "Goalkeeping", "int"),
    StatDef("saves_tipped", "Saves Tipped", "SvT", "Goalkeeping", "int"),
    # ── Physical ──
    StatDef("distance_p90", "Distance (km) per 90", "Dist/90", "Physical", "f2", is_per90=True),
    StatDef("sprints_p90", "High Intensity Sprints per 90", "Spr/90", "Physical", "f1", is_per90=True),
    # ── Derived ──
    StatDef("ga_p90", "Goals + Assists per 90", "G+A/90", "Derived", "f2", is_per90=True),
    StatDef("xg_xa_p90", "xG + xA per 90", "xGI/90", "Derived", "f2", is_per90=True),
    StatDef("npxg_xa_p90", "npxG + xA per 90", "npxGI/90", "Derived", "f2", is_per90=True),
    StatDef("xg_overperf", "Goals − xG", "G−xG", "Derived", "f2"),
    StatDef("xa_overperf", "Assists − xA", "A−xA", "Derived", "f2"),
    StatDef("poss_net_p90", "Net Possession per 90", "Pos±/90", "Derived", "f2", is_per90=True),
    # ── Scouting (always available even without match minutes!) ──
    StatDef("proj_ca", "Projected CA", "Proj CA", "Scouting", "f1", is_match_stat=False),
    StatDef("ca", "Current Ability", "CA", "Scouting", "ca", is_match_stat=False),
    StatDef("pa", "Potential Ability", "PA", "Scouting", "ca", is_match_stat=False),
    StatDef("best_ip_score", "Best IP Role Score", "IP", "Scouting", "f1", is_match_stat=False),
    StatDef("best_oop_score", "Best OOP Role Score", "OOP", "Scouting", "f1", is_match_stat=False),
    StatDef("dev_pct", "Development %", "Dev%", "Scouting", "pct", is_match_stat=False),
    StatDef("age", "Age", "Age", "Scouting", "int", higher_is_better=False, is_match_stat=False),
    StatDef("value_num", "Transfer Value", "Value", "Scouting", "money", is_match_stat=False),
    StatDef("wage_wk_num", "Weekly Wage", "Wage/wk", "Scouting", "money", higher_is_better=False, is_match_stat=False),
    StatDef("pace", "Pace", "Pac", "Scouting", "int", is_match_stat=False),
    StatDef("acc", "Acceleration", "Acc", "Scouting", "int", is_match_stat=False),
    StatDef("sta", "Stamina", "Sta", "Scouting", "int", is_match_stat=False),
    StatDef("jmp", "Jumping Reach", "Jmp", "Scouting", "int", is_match_stat=False),
)

STAT_BY_KEY: dict[str, StatDef] = {s.key: s for s in STAT_DEFS}
STAT_KEYS_89: tuple[str, ...] = (
    *(s.key for s in STAT_DEFS),
    "_prog_pass_share",
    "_key_pass_share",
    "_opc_share",
    "_key_tkl_share",
)
STAT_ID_BY_KEY: dict[str, int] = {k: i for i, k in enumerate(STAT_KEYS_89)}
PRIMARY_POS_LABELS: tuple[str, ...] = (
    "GK", "DC", "DL", "DR", "WBL", "WBR", "DM", "MC", "ML", "MR", "AMC", "AML", "AMR", "ST",
)
POS_BUCKET_LABELS: tuple[str, ...] = ("GK", "DEF", "MID", "FWD")
POS_BUCKET_ID: dict[str, int] = {"GK": 0, "DEF": 1, "MID": 2, "FWD": 3}
POS_PILL_BITS: dict[str, int] = {
    "ALL": 0,
    "GK": 1 << 0,
    "DEF": (1 << 1) | (1 << 2) | (1 << 3) | (1 << 4) | (1 << 5),
    "MID": (1 << 6) | (1 << 7) | (1 << 8) | (1 << 9) | (1 << 10),
    "FWD": (1 << 11) | (1 << 12) | (1 << 13),
    "DC": 1 << 1,
    "DL": 1 << 2,
    "DR": 1 << 3,
    "WBL": 1 << 4,
    "WBR": 1 << 5,
    "DM": 1 << 6,
    "MC": 1 << 7,
    "ML": 1 << 8,
    "MR": 1 << 9,
    "AMC": 1 << 10,
    "AML": 1 << 11,
    "AMR": 1 << 12,
    "ST": 1 << 13,
}
COHORT_MODE_ID: dict[str, int] = {"same_pos": 0, "same_bucket": 1, "all": 2, "shortlist": 3}
COHORT_ID_TO_MODE: tuple[str, ...] = ("same_pos", "same_bucket", "all", "shortlist")
STAT_GROUPS: tuple[str, ...] = (
    "General", "Attacking", "Passing", "Defending", "Goalkeeping", "Physical", "Derived", "Scouting",
)
STATS_BY_GROUP: dict[str, list[StatDef]] = {
    g: [s for s in STAT_DEFS if s.group == g] for g in STAT_GROUPS
}

# Category presets for the Statistics table (compact high-signal column sets per tab)
TABLE_PRESET_COLS: dict[str, tuple[str, ...]] = {
    "General": ("minutes", "apps", "starts", "avg_rating", "goals", "assists", "pom", "yellow_cards", "red_cards", "fouls_made"),
    "Attacking": ("minutes", "goals_p90", "xg_p90", "npxg_p90", "shots_p90", "sot_p90", "sot_pct", "conv_pct", "assists_p90", "xa_p90", "ccc_p90", "dribbles_p90"),
    "Passing": ("minutes", "pass_att_p90", "pass_comp_p90", "pass_pct", "prog_pass_p90", "key_pass_p90", "op_key_pass_p90", "cross_att_p90", "cross_comp_p90", "cross_pct"),
    "Defending": ("minutes", "tkl_att_p90", "tkl_comp_p90", "tkl_pct", "key_tkl_p90", "interceptions_p90", "press_att_p90", "press_comp_p90", "clearances_p90", "hdrs_won_p90", "hdrs_pct", "poss_won_p90"),
    "Goalkeeping": ("minutes", "apps", "clean_sheets", "goals_allowed_p90", "xg_prev_p90", "save_pct", "saves_held", "saves_parried", "saves_tipped", "avg_rating"),
    "Physical": ("minutes", "apps", "distance_p90", "sprints_p90", "pace", "acc", "sta", "jmp", "avg_rating"),
    "Derived": ("minutes", "ga_p90", "xg_xa_p90", "npxg_xa_p90", "xg_overperf", "xa_overperf", "poss_net_p90", "avg_rating"),
    "Scouting": ("age", "ca", "pa", "proj_ca", "dev_pct", "best_ip_score", "best_oop_score", "value_num", "wage_wk_num", "pace", "acc", "sta", "jmp"),
}

# Default 8-axis Statistical Radar sets (matching FMST26 screenshots!)
DEFAULT_RADAR_OUTFIELD: tuple[str, ...] = (
    "goals_p90",
    "press_comp_p90",
    "tkl_comp_p90",
    "prog_pass_p90",
    "key_pass_p90",
    "pass_pct",
    "xa_p90",
    "xg_p90",
)
DEFAULT_RADAR_DEFENDER: tuple[str, ...] = (
    "tkl_comp_p90",
    "tkl_pct",
    "interceptions_p90",
    "clearances_p90",
    "hdrs_won_p90",
    "hdrs_pct",
    "prog_pass_p90",
    "pass_pct",
)
DEFAULT_RADAR_GK: tuple[str, ...] = (
    "save_pct",
    "xg_prev_p90",
    "goals_allowed_p90",
    "clean_sheets",
    "pass_pct",
    "avg_rating",
)
DEFAULT_RADAR_SCOUTING: tuple[str, ...] = (
    "ca",
    "proj_ca",
    "best_ip_score",
    "best_oop_score",
    "pace",
    "acc",
    "sta",
    "jmp",
)

# Position Benchmark composite categories
BENCHMARK_CATEGORIES: dict[str, tuple[str, ...]] = {
    "Attacking Actions": ("goals_p90", "xg_p90", "shots_p90", "sot_p90", "assists_p90", "xa_p90", "dribbles_p90"),
    "Passing & Creation": ("pass_comp_p90", "pass_pct", "prog_pass_p90", "key_pass_p90", "xa_p90", "ccc_p90"),
    "Defending & Pressing": ("tkl_comp_p90", "tkl_pct", "interceptions_p90", "press_comp_p90", "clearances_p90", "poss_won_p90"),
    "Aerial & Physical": ("hdrs_won_p90", "hdrs_pct", "distance_p90", "sprints_p90"),
    "Goalkeeping": ("save_pct", "xg_prev_p90", "goals_allowed_p90", "clean_sheets", "avg_rating"),
    "Overall Production": ("avg_rating", "ga_p90", "xg_xa_p90", "pass_pct", "prog_pass_p90", "tkl_comp_p90", "poss_won_p90"),
    "Scouting Ability": ("ca", "proj_ca", "best_ip_score", "best_oop_score"),
}

# Per-90 Breakdown 3x2 panels (matching player-stats-modal-per90_229677.png & player-modal-compare_229677.png!)
# Each item: (label, value_key, optional_pct_key)
PER90_BREAKDOWN_PANELS: tuple[tuple[str, tuple[tuple[str, str, str | None], ...]], ...] = (
    ("Passing", (
        ("Pass Att", "pass_att_p90", None),
        ("Pass Comp", "pass_comp_p90", "pass_pct"),
        ("Prog Pass", "prog_pass_p90", "_prog_pass_share"),
        ("Key Pass", "key_pass_p90", "_key_pass_share"),
    )),
    ("Shooting", (
        ("Shots", "shots_p90", None),
        ("SoT", "sot_p90", "sot_pct"),
        ("Goals", "goals_p90", "conv_pct"),
    )),
    ("Crossing", (
        ("Cross Att", "cross_att_p90", None),
        ("Cross Comp", "cross_comp_p90", "cross_pct"),
        ("OPC Att", "opc_att_p90", "_opc_share"),
        ("OPC Comp", "opc_comp_p90", "opc_pct"),
    )),
    ("Defending", (
        ("Tkl Att", "tkl_att_p90", None),
        ("Tackles", "tkl_comp_p90", "tkl_pct"),
        ("Key Tkls", "key_tkl_p90", "_key_tkl_share"),
    )),
    ("Pressing", (
        ("Press Att", "press_att_p90", None),
        ("Press Comp", "press_comp_p90", "press_pct"),
    )),
    ("Aerial", (
        ("Hdrs Att", "hdrs_att_p90", None),
        ("Hdrs Won", "hdrs_won_p90", "hdrs_pct"),
    )),
)

PER90_BREAKDOWN_GK_PANELS: tuple[tuple[str, tuple[tuple[str, str, str | None], ...]], ...] = (
    ("Goalkeeping", (
        ("Goals Allowed", "goals_allowed_p90", None),
        ("xG Prevented", "xg_prev_p90", None),
        ("Save %", "save_pct", None),
        ("Clean Sheets", "clean_sheets", None),
    )),
    ("Passing", (
        ("Pass Att", "pass_att_p90", None),
        ("Pass Comp", "pass_comp_p90", "pass_pct"),
        ("Prog Pass", "prog_pass_p90", "_prog_pass_share"),
    )),
    ("Saves Split", (
        ("Saves Held", "saves_held", None),
        ("Saves Parried", "saves_parried", None),
        ("Saves Tipped", "saves_tipped", None),
    )),
)

# Position group classification for Scatter plot coloring & benchmark peers
_POS_TOKEN_TO_BUCKET = {
    "GK": "GK",
    "DC": "DEF", "DL": "DEF", "DR": "DEF", "WBL": "DEF", "WBR": "DEF",
    "DM": "MID", "MC": "MID", "ML": "MID", "MR": "MID", "AMC": "MID",
    "AML": "FWD", "AMR": "FWD", "ST": "FWD",
}
_POS_PRIORITY_ORDER = ("ST", "AML", "AMR", "AMC", "MC", "DM", "MR", "ML", "WBR", "WBL", "DR", "DL", "DC", "GK")
_FM_GROUP_SIDE_MAP: dict[str, dict[str, str]] = {
    "D": {"L": "DL", "C": "DC", "R": "DR"},
    "WB": {"L": "WBL", "R": "WBR"},
    "M": {"L": "ML", "C": "MC", "R": "MR"},
    "AM": {"L": "AML", "C": "AMC", "R": "AMR"},
    "ST": {"C": "ST"},
}


def expand_fm_positions(positions_str: str, is_gk: bool = False) -> set[str]:
    """Parse FM formatted positions ('D (RC), WB (R), DM, M (C), AM (RLC), ST (C)') or bare tokens into canonical keys."""
    out: set[str] = set()
    if is_gk:
        out.add("GK")
    raw = str(positions_str or "").strip()
    if not raw:
        return out
    for part in raw.split(","):
        tok = part.strip().upper()
        if not tok:
            continue
        if tok in _POS_TOKEN_TO_BUCKET:
            out.add(tok)
            continue
        compact = tok.replace(" ", "")
        if compact in _POS_TOKEN_TO_BUCKET:
            out.add(compact)
            continue
        if "(" in compact and compact.endswith(")"):
            grp, sides = compact.split("(", 1)
            sides = sides[:-1]
            smap = _FM_GROUP_SIDE_MAP.get(grp)
            if smap:
                for ch in sides:
                    mapped = smap.get(ch)
                    if mapped:
                        out.add(mapped)
                continue
        if compact.startswith("ST"):
            out.add("ST")
        elif compact == "GK":
            out.add("GK")
    return out


def primary_position_token(positions_str: str, is_gk: bool = False) -> str:
    if is_gk:
        return "GK"
    toks = expand_fm_positions(positions_str, is_gk=is_gk)
    if not toks:
        return "MC"
    for p in _POS_PRIORITY_ORDER:
        if p in toks:
            return p
    return next(iter(toks))


def position_bucket(positions_str: str, is_gk: bool = False) -> str:
    tok = primary_position_token(positions_str, is_gk=is_gk)
    return _POS_TOKEN_TO_BUCKET.get(tok, "MID")


def _safe_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        fv = float(v)
        return fv if math.isfinite(fv) else None
    except (TypeError, ValueError):
        return None


def _safe_int(v: Any) -> int:
    if v is None:
        return 0
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _p90(val: float, mins: int) -> float:
    return (val * 90.0 / mins) if mins > 0 else 0.0


def _pct(num: float, den: float) -> float:
    return (num * 100.0 / den) if den > 0 else 0.0


def _stat_record_to_dict(st: Any) -> dict[str, Any]:
    mins = _safe_int(getattr(st, "minutes", 0))
    starts = _safe_int(getattr(st, "starts", 0))
    subs = _safe_int(getattr(st, "substitute_appearances", 0))
    apps = starts + subs
    rated = _safe_int(getattr(st, "rated_appearances", 0))
    avg_r = _safe_float(getattr(st, "average_rating", None))
    if avg_r is not None and (avg_r <= 0.0 or avg_r > 10.0):
        avg_r = None
    pom = _safe_int(getattr(st, "player_of_the_match", 0))
    yc = _safe_int(getattr(st, "yellow_cards", 0))
    rc = _safe_int(getattr(st, "red_cards", 0))
    fm = _safe_int(getattr(st, "fouls_made", 0))
    fa = _safe_int(getattr(st, "fouls_against", 0))
    offs = _safe_int(getattr(st, "offsides", 0))

    gls = _safe_int(getattr(st, "goals", 0))
    ast = _safe_int(getattr(st, "assists", 0))
    xg = _safe_float(getattr(st, "expected_goals", None)) or 0.0
    npxg = _safe_float(getattr(st, "non_penalty_expected_goals", None))
    if npxg is None:
        npxg = xg
    xa = _safe_float(getattr(st, "expected_assists", None)) or 0.0
    sh = _safe_int(getattr(st, "shots", 0))
    sot = _safe_int(getattr(st, "shots_on_target", 0))
    sh_ob = _safe_int(getattr(st, "shots_outside_box", 0))
    ccc = _safe_int(getattr(st, "clear_cut_chances_created", 0))
    drb = _safe_int(getattr(st, "dribbles", 0))
    pens = _safe_int(getattr(st, "penalties_scored", 0))
    fks = _safe_int(getattr(st, "free_kick_shots", 0))

    pa = _safe_int(getattr(st, "passes_attempted", 0))
    pc = _safe_int(getattr(st, "passes_completed", 0))
    prgp = _safe_int(getattr(st, "progressive_passes", 0))
    kp = _safe_int(getattr(st, "key_passes", 0))
    opkp = _safe_int(getattr(st, "open_play_key_passes", 0))
    cra = _safe_int(getattr(st, "crosses_attempted", 0))
    crc = _safe_int(getattr(st, "crosses_completed", 0))
    opca = _safe_int(getattr(st, "open_play_crosses_attempted", 0))
    opcc = _safe_int(getattr(st, "open_play_crosses_completed", 0))

    tkla = _safe_int(getattr(st, "tackles_attempted", 0))
    tklc = _safe_int(getattr(st, "tackles_completed", 0))
    ktkl = _safe_int(getattr(st, "key_tackles", 0))
    inter = _safe_int(getattr(st, "interceptions", 0))
    prsa = _safe_int(getattr(st, "pressures_attempted", 0))
    prsc = _safe_int(getattr(st, "pressures_completed", 0))
    blks = _safe_int(getattr(st, "blocks", 0))
    shb = _safe_int(getattr(st, "shots_blocked", 0))
    clr = _safe_int(getattr(st, "clearances", 0))
    hdra = _safe_int(getattr(st, "aerial_challenges_attempted", 0))
    hdrw = _safe_int(getattr(st, "headers_won", 0))
    khdr = _safe_int(getattr(st, "key_headers", 0))
    posw = _safe_int(getattr(st, "possession_won", 0))
    posl = _safe_int(getattr(st, "possession_lost", 0))
    err = _safe_int(getattr(st, "mistakes_leading_to_goal", 0))

    cs = _safe_int(getattr(st, "clean_sheets", 0))
    ga = _safe_int(getattr(st, "goals_allowed", 0))
    xgp = _safe_float(getattr(st, "expected_goals_prevented", None)) or 0.0
    svh = _safe_int(getattr(st, "saves_held", 0))
    svp = _safe_int(getattr(st, "saves_parried", 0))
    svt = _safe_int(getattr(st, "saves_tipped", 0))
    sot_f = _safe_int(getattr(st, "shots_on_target_faced", 0))
    sv_pct = _safe_float(getattr(st, "save_percent", None))
    if sv_pct is None:
        tot_sv = svh + svp + svt
        if sot_f > 0:
            sv_pct = _pct(tot_sv, sot_f)
        elif tot_sv + ga > 0:
            sv_pct = _pct(tot_sv, tot_sv + ga)

    dist = _safe_float(getattr(st, "distance_km", None)) or 0.0
    spr = _safe_int(getattr(st, "high_intensity_sprints", 0))

    return {
        "minutes": mins, "starts": starts, "sub_apps": subs, "apps": apps,
        "rated_apps": rated, "avg_rating": avg_r, "pom": pom,
        "yellow_cards": yc, "red_cards": rc, "fouls_made": fm, "fouls_against": fa, "offsides": offs,
        "goals": gls, "assists": ast, "xg": xg, "npxg": npxg, "xa": xa,
        "shots": sh, "sot": sot, "shots_out_box": sh_ob, "ccc": ccc, "dribbles": drb,
        "pens_scored": pens, "fk_shots": fks,
        "pass_att": pa, "pass_comp": pc, "prog_pass": prgp, "key_pass": kp, "op_key_pass": opkp,
        "cross_att": cra, "cross_comp": crc, "opc_att": opca, "opc_comp": opcc,
        "tkl_att": tkla, "tkl_comp": tklc, "key_tkl": ktkl, "interceptions": inter,
        "press_att": prsa, "press_comp": prsc, "blocks": blks, "shots_blocked": shb,
        "clearances": clr, "hdrs_att": hdra, "hdrs_won": hdrw, "key_hdrs": khdr,
        "poss_won": posw, "poss_lost": posl, "mistakes_goal": err,
        "clean_sheets": cs, "goals_allowed": ga, "xg_prev": xgp,
        "saves_held": svh, "saves_parried": svp, "saves_tipped": svt, "sot_faced": sot_f, "save_pct_raw": sv_pct,
        "distance_km": dist, "sprints": spr,
    }


def _merge_stat_dicts(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    int_sum = (
        "minutes", "starts", "sub_apps", "apps", "pom", "yellow_cards", "red_cards",
        "fouls_made", "fouls_against", "offsides", "goals", "assists", "shots", "sot",
        "shots_out_box", "ccc", "dribbles", "pens_scored", "fk_shots",
        "pass_att", "pass_comp", "prog_pass", "key_pass", "op_key_pass",
        "cross_att", "cross_comp", "opc_att", "opc_comp",
        "tkl_att", "tkl_comp", "key_tkl", "interceptions", "press_att", "press_comp",
        "blocks", "shots_blocked", "clearances", "hdrs_att", "hdrs_won", "key_hdrs",
        "poss_won", "poss_lost", "mistakes_goal", "clean_sheets", "goals_allowed",
        "saves_held", "saves_parried", "saves_tipped", "sot_faced", "sprints",
    )
    flt_sum = ("xg", "npxg", "xa", "xg_prev", "distance_km")
    for k in int_sum:
        out[k] = out.get(k, 0) + b.get(k, 0)
    for k in flt_sum:
        out[k] = out.get(k, 0.0) + b.get(k, 0.0)
    # Weighted average rating by rated_apps (or apps)
    w_a = max(0, int(a.get("rated_apps") or a.get("apps") or 0))
    w_b = max(0, int(b.get("rated_apps") or b.get("apps") or 0))
    ra, rb = a.get("avg_rating"), b.get("avg_rating")
    if ra is not None and rb is not None:
        if (w_a + w_b) > 0:
            out["avg_rating"] = (ra * w_a + rb * w_b) / (w_a + w_b)
            out["rated_apps"] = w_a + w_b
        else:
            out["avg_rating"] = 0.5 * (ra + rb)
            out["rated_apps"] = 0
    elif ra is not None:
        out["avg_rating"] = ra
        out["rated_apps"] = w_a
    elif rb is not None:
        out["avg_rating"] = rb
        out["rated_apps"] = w_b
    out["save_pct_raw"] = None
    return out


def _finalize_metrics(raw: dict[str, Any]) -> dict[str, Any]:
    mins = int(raw.get("minutes") or 0)
    pa = raw.get("pass_att", 0)
    pc = raw.get("pass_comp", 0)
    sh = raw.get("shots", 0)
    sot = raw.get("sot", 0)
    gls = raw.get("goals", 0)
    ast = raw.get("assists", 0)
    xg = raw.get("xg", 0.0)
    npxg = raw.get("npxg", 0.0)
    xa = raw.get("xa", 0.0)
    cra = raw.get("cross_att", 0)
    crc = raw.get("cross_comp", 0)
    opca = raw.get("opc_att", 0)
    opcc = raw.get("opc_comp", 0)
    tkla = raw.get("tkl_att", 0)
    tklc = raw.get("tkl_comp", 0)
    prsa = raw.get("press_att", 0)
    prsc = raw.get("press_comp", 0)
    hdra = raw.get("hdrs_att", 0)
    hdrw = raw.get("hdrs_won", 0)
    ga = raw.get("goals_allowed", 0)
    tot_sv = raw.get("saves_held", 0) + raw.get("saves_parried", 0) + raw.get("saves_tipped", 0)
    sot_f = raw.get("sot_faced", 0)
    sv_pct = raw.get("save_pct_raw")
    if sv_pct is None:
        if sot_f > 0:
            sv_pct = _pct(tot_sv, sot_f)
        elif (tot_sv + ga) > 0:
            sv_pct = _pct(tot_sv, tot_sv + ga)

    return {
        "minutes": mins,
        "apps": raw.get("apps", 0),
        "starts": raw.get("starts", 0),
        "sub_apps": raw.get("sub_apps", 0),
        "avg_rating": round(raw["avg_rating"], 2) if raw.get("avg_rating") is not None else None,
        "pom": raw.get("pom", 0),
        "yellow_cards": raw.get("yellow_cards", 0),
        "red_cards": raw.get("red_cards", 0),
        "fouls_made": raw.get("fouls_made", 0),
        "fouls_against": raw.get("fouls_against", 0),
        "offsides": raw.get("offsides", 0),
        "goals": gls,
        "goals_p90": round(_p90(gls, mins), 2),
        "xg": round(xg, 2),
        "xg_p90": round(_p90(xg, mins), 2),
        "npxg_p90": round(_p90(npxg, mins), 2),
        "xg_per_shot": round(xg / sh, 2) if sh > 0 else 0.0,
        "shots_p90": round(_p90(sh, mins), 2),
        "sot_p90": round(_p90(sot, mins), 2),
        "sot_pct": round(_pct(sot, sh), 1),
        "conv_pct": round(_pct(gls, sh), 1),
        "shots_out_box_p90": round(_p90(raw.get("shots_out_box", 0), mins), 2),
        "assists": ast,
        "assists_p90": round(_p90(ast, mins), 2),
        "xa_p90": round(_p90(xa, mins), 2),
        "ccc_p90": round(_p90(raw.get("ccc", 0), mins), 2),
        "dribbles_p90": round(_p90(raw.get("dribbles", 0), mins), 2),
        "pass_att_p90": round(_p90(pa, mins), 2),
        "pass_comp_p90": round(_p90(pc, mins), 2),
        "pass_pct": round(_pct(pc, pa), 1),
        "prog_pass_p90": round(_p90(raw.get("prog_pass", 0), mins), 2),
        "key_pass_p90": round(_p90(raw.get("key_pass", 0), mins), 2),
        "op_key_pass_p90": round(_p90(raw.get("op_key_pass", 0), mins), 2),
        "cross_att_p90": round(_p90(cra, mins), 2),
        "cross_comp_p90": round(_p90(crc, mins), 2),
        "cross_pct": round(_pct(crc, cra), 1),
        "opc_att_p90": round(_p90(opca, mins), 2),
        "opc_comp_p90": round(_p90(opcc, mins), 2),
        "opc_pct": round(_pct(opcc, opca), 1),
        "tkl_att_p90": round(_p90(tkla, mins), 2),
        "tkl_comp_p90": round(_p90(tklc, mins), 2),
        "tkl_pct": round(_pct(tklc, tkla), 1),
        "key_tkl_p90": round(_p90(raw.get("key_tkl", 0), mins), 2),
        "interceptions_p90": round(_p90(raw.get("interceptions", 0), mins), 2),
        "press_att_p90": round(_p90(prsa, mins), 2),
        "press_comp_p90": round(_p90(prsc, mins), 2),
        "press_pct": round(_pct(prsc, prsa), 1),
        "blocks_p90": round(_p90(raw.get("blocks", 0), mins), 2),
        "shots_blocked_p90": round(_p90(raw.get("shots_blocked", 0), mins), 2),
        "clearances_p90": round(_p90(raw.get("clearances", 0), mins), 2),
        "hdrs_att_p90": round(_p90(hdra, mins), 2),
        "hdrs_won_p90": round(_p90(hdrw, mins), 2),
        "hdrs_pct": round(_pct(hdrw, hdra), 1),
        "key_hdrs_p90": round(_p90(raw.get("key_hdrs", 0), mins), 2),
        "poss_won_p90": round(_p90(raw.get("poss_won", 0), mins), 2),
        "poss_lost_p90": round(_p90(raw.get("poss_lost", 0), mins), 2),
        "mistakes_goal": raw.get("mistakes_goal", 0),
        "clean_sheets": raw.get("clean_sheets", 0),
        "goals_allowed_p90": round(_p90(ga, mins), 2),
        "xg_prev_p90": round(_p90(raw.get("xg_prev", 0.0), mins), 2),
        "save_pct": round(sv_pct, 1) if sv_pct is not None else 0.0,
        "saves_held": raw.get("saves_held", 0),
        "saves_parried": raw.get("saves_parried", 0),
        "saves_tipped": raw.get("saves_tipped", 0),
        "distance_p90": round(_p90(raw.get("distance_km", 0.0), mins), 2),
        "sprints_p90": round(_p90(raw.get("sprints", 0), mins), 1),
        "ga_p90": round(_p90(gls + ast, mins), 2),
        "xg_xa_p90": round(_p90(xg + xa, mins), 2),
        "npxg_xa_p90": round(_p90(npxg + xa, mins), 2),
        "xg_overperf": round(gls - xg, 2),
        "xa_overperf": round(ast - xa, 2),
        "poss_net_p90": round(_p90(raw.get("poss_won", 0) - raw.get("poss_lost", 0), mins), 2),
        # Internal share percentages for Per-90 Breakdown badges (like screenshot 2!)
        "_prog_pass_share": round(_pct(raw.get("prog_pass", 0), pa), 1),
        "_key_pass_share": round(_pct(raw.get("key_pass", 0), pa), 1),
        "_opc_share": round(_pct(opca, cra), 1),
        "_key_tkl_share": round(_pct(raw.get("key_tkl", 0), tkla), 1),
    }


def load_season_stats_from_fm(save_path: Path) -> dict[int, dict[str, Any]]:
    """Lazily extract full per-player advanced season stats from an FM27 .fm file (zero cost on normal load!).

    Returns dict keyed by save_uid -> finalized per-90 & totals metrics dict.
    """
    if not save_path or not save_path.is_file() or save_path.suffix.lower() != ".fm":
        return {}
    import fmsave

    overall_by_uid: dict[int, dict[str, Any]] = {}
    league_by_uid: dict[int, dict[str, Any]] = {}
    comp_sum_by_uid: dict[int, dict[str, Any]] = {}
    cal_by_uid: dict[int, dict[str, Any]] = {}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with fmsave.open(save_path) as save:
            for st in save.player_season_stats():
                uid = getattr(st, "player_uid", None)
                if uid is None:
                    continue
                suid = int(uid)
                kind_s = str(getattr(st, "kind", "") or "").lower()
                d = _stat_record_to_dict(st)
                if d["minutes"] <= 0 and d["apps"] <= 0:
                    continue
                if kind_s == "overall":
                    if suid in overall_by_uid:
                        overall_by_uid[suid] = _merge_stat_dicts(overall_by_uid[suid], d)
                    else:
                        overall_by_uid[suid] = d
                elif kind_s == "league":
                    if suid in league_by_uid:
                        league_by_uid[suid] = _merge_stat_dicts(league_by_uid[suid], d)
                    else:
                        league_by_uid[suid] = d
                    if suid in comp_sum_by_uid:
                        comp_sum_by_uid[suid] = _merge_stat_dicts(comp_sum_by_uid[suid], d)
                    else:
                        comp_sum_by_uid[suid] = d
                elif kind_s in ("continental", "cup"):
                    if suid in comp_sum_by_uid:
                        comp_sum_by_uid[suid] = _merge_stat_dicts(comp_sum_by_uid[suid], d)
                    else:
                        comp_sum_by_uid[suid] = d
                elif kind_s == "calendar_year_overall":
                    if suid in cal_by_uid:
                        cal_by_uid[suid] = _merge_stat_dicts(cal_by_uid[suid], d)
                    else:
                        cal_by_uid[suid] = d

    all_uids = set(overall_by_uid) | set(comp_sum_by_uid) | set(league_by_uid) | set(cal_by_uid)
    out: dict[int, dict[str, Any]] = {}
    for suid in all_uids:
        ov = overall_by_uid.get(suid)
        cs = comp_sum_by_uid.get(suid)
        lg = league_by_uid.get(suid)
        cal = cal_by_uid.get(suid)
        # Prefer OVERALL when it has minutes & richest detail, else comp_sum / league / calendar_year (or 0-min fallback)
        chosen = (
            (ov if (ov and ov["minutes"] > 0) else None)
            or (cs if (cs and cs["minutes"] > 0) else None)
            or (lg if (lg and lg["minutes"] > 0) else None)
            or (cal if (cal and cal["minutes"] > 0) else None)
            or ov or cs or lg or cal
        )
        if chosen:
            out[suid] = _finalize_metrics(chosen)
    return out


def format_stat_value(key: str, val: Any, currency: str = "EUR", eur_rate: float = 1.18) -> str:
    if val is None:
        return "—"
    sd = STAT_BY_KEY.get(key)
    fmt = sd.fmt if sd else "f2"
    try:
        fv = float(val)
        if not math.isfinite(fv):
            return "—"
        if fmt == "int" or fmt == "ca":
            return f"{int(round(fv)):,}"
        if fmt == "f1":
            return f"{fv:.1f}"
        if fmt == "f2":
            return f"{fv:.2f}"
        if fmt == "pct":
            return f"{fv:.0f}%"
        if fmt == "money":
            import analyze as core_analyze
            if fv <= 0:
                return "—"
            txt = core_analyze.format_money_in_currency(fv, currency=currency, eur_rate=eur_rate)
            return txt or "—"
    except (TypeError, ValueError, OverflowError):
        return "—"
    return str(val)


def compute_cohort_stats(
    records: list[dict[str, Any]],
    stat_keys: list[str],
) -> dict[str, dict[str, Any]]:
    """Precompute sorted values, min, max, mean for each requested stat over a cohort."""
    out: dict[str, dict[str, Any]] = {}
    for key in stat_keys:
        vals: list[float] = []
        for rec in records:
            v = rec.get(key)
            if v is not None:
                try:
                    fv = float(v)
                    if math.isfinite(fv):
                        vals.append(fv)
                except (TypeError, ValueError):
                    pass
        if not vals:
            out[key] = {"sorted": [], "min": 0.0, "max": 0.0, "p02": 0.0, "p98": 0.0, "mean": 0.0, "n": 0}
        else:
            vals.sort()
            nv = len(vals)
            i02 = min(nv - 1, max(0, int((nv - 1) * 0.02)))
            i98 = min(nv - 1, max(0, int((nv - 1) * 0.98)))
            out[key] = {
                "sorted": vals,
                "min": vals[0],
                "max": vals[-1],
                "p02": vals[i02],
                "p98": vals[i98],
                "mean": sum(vals) / nv,
                "n": nv,
            }
    return out


def percentile_in_sorted(sorted_vals: list[float], val: float, *, higher_is_better: bool = True) -> float:
    """Return 0..100 percentile rank (higher = better performance)."""
    n = len(sorted_vals)
    if n == 0:
        return 50.0
    if n == 1:
        s0 = sorted_vals[0]
        if val == s0:
            return 50.0
        pct = 100.0 if val > s0 else 0.0
        return pct if higher_is_better else (100.0 - pct)
    # Binary search mid-rank for ties
    import bisect
    lo = bisect.bisect_left(sorted_vals, val)
    hi = bisect.bisect_right(sorted_vals, val)
    rank = 0.5 * (lo + hi)
    pct = (rank / n) * 100.0
    if not higher_is_better:
        pct = 100.0 - pct
    return max(0.0, min(100.0, pct))


def minmax_norm(vmin: float, vmax: float, val: float, *, higher_is_better: bool = True) -> float:
    """Return 0..1 min-max normalized value (1.0 = best)."""
    span = vmax - vmin
    if span <= 1e-9:
        return 0.5
    t = (val - vmin) / span
    if not higher_is_better:
        t = 1.0 - t
    return max(0.0, min(1.0, t))
