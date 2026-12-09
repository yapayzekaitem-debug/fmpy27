# language: Python 3.12+, file: logic/save_importer.py, target: Fast Rust-first save importer with seamless Python fmsave fallback and precomputed ratings/dev
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import sqlite3
import struct
import sys
import warnings
import zlib
from array import array
from collections.abc import Iterable, Iterator
from contextlib import closing
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import Any

import analyze as core_analyze
from dev import compute_development_from_inputs, is_gk_pos_tuple
from dwrs import ATTR_INDEX, DwrsEngine, decode_pos_mask
from exporter_io import player_export_id

LOGIC_DIR = Path(__file__).resolve().parent
_PACK_DEV_14H = struct.Struct("<14h").pack
_UNPACK_U32 = struct.Struct("<I").unpack_from
_UNPACK_I32 = struct.Struct("<i").unpack_from

_SAVE_DB_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS players (
    row_id INTEGER PRIMARY KEY,
    uid INTEGER, save_uid INTEGER UNIQUE, name TEXT, name_l TEXT, age INTEGER,
    birth_date TEXT, club TEXT, club_l TEXT, club_uid INTEGER, is_free INTEGER, gender INTEGER,
    nation_flags TEXT, nation_code TEXT, nation_keys TEXT, nation_search TEXT,
    nation_ids TEXT, hg_nation_ids TEXT, hg_club_uids TEXT, height_num INTEGER,
    left_foot INTEGER, right_foot INTEGER, on_loan INTEGER, loan_parent_club_uid INTEGER,
    value_num INTEGER, release_clause_num INTEGER, release_clause_info TEXT, wage_wk_num INTEGER, wage_yr_num INTEGER,
    contract_end_str TEXT, squad_status TEXT,
    caps INTEGER, apps INTEGER, goals INTEGER, assists INTEGER, avg_rating REAL,
    ca INTEGER, pa INTEGER, gap INTEGER, dev_pct REAL, ga_dev_pct REAL, proj_ca REAL,
    prof INTEGER, amb INTEGER, pres INTEGER, det INTEGER, work_rate INTEGER,
    nat_fit INTEGER, inj INTEGER, cons INTEGER, imp_m INTEGER,
    loyalty INTEGER, adaptability INTEGER, sportsmanship INTEGER,
    temperament INTEGER, controversy INTEGER, versatility INTEGER, dirtiness INTEGER,
    rep_current INTEGER, rep_home INTEGER, rep_world INTEGER, rep_bucket INTEGER, club_reputation INTEGER,
    best_ip_role TEXT, best_ip_score REAL, best_oop_role TEXT, best_oop_score REAL,
    pure_ip_role TEXT, pure_ip_score REAL, pure_oop_role TEXT, pure_oop_score REAL,
    positions TEXT, is_gk INTEGER,
    pace INTEGER, acc INTEGER, sta INTEGER, jmp INTEGER,
    attr_vec BLOB, pos_tuple BLOB, dev_inputs BLOB, skill_ids BLOB
);
"""

_SAVE_DB_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_uid ON players(uid)",
    "CREATE INDEX IF NOT EXISTS idx_ca ON players(ca)",
    "CREATE INDEX IF NOT EXISTS idx_pa ON players(pa)",
    "CREATE INDEX IF NOT EXISTS idx_proj_ca ON players(proj_ca)",
    "CREATE INDEX IF NOT EXISTS idx_dev_pct ON players(dev_pct)",
    "CREATE INDEX IF NOT EXISTS idx_ga_dev_pct ON players(ga_dev_pct)",
    "CREATE INDEX IF NOT EXISTS idx_age ON players(age)",
    "CREATE INDEX IF NOT EXISTS idx_club_uid ON players(club_uid)",
    "CREATE INDEX IF NOT EXISTS idx_loan_parent_club_uid ON players(loan_parent_club_uid)",
    "CREATE INDEX IF NOT EXISTS idx_is_free ON players(is_free) WHERE is_free = 1",
    "CREATE INDEX IF NOT EXISTS idx_gender ON players(gender)",
    "CREATE INDEX IF NOT EXISTS idx_best_ip_score ON players(best_ip_score)",
]

_SAVE_DB_INSERT_COLS = (
    "uid, save_uid, name, name_l, age, birth_date, club, club_l, club_uid, is_free, gender,"
    " nation_flags, nation_code, nation_keys, nation_search, nation_ids, hg_nation_ids, hg_club_uids,"
    " height_num, left_foot, right_foot, on_loan, loan_parent_club_uid, value_num, release_clause_num, release_clause_info, wage_wk_num, wage_yr_num,"
    " contract_end_str, squad_status, caps, apps, goals, assists, avg_rating,"
    " ca, pa, gap, dev_pct, ga_dev_pct, proj_ca,"
    " prof, amb, pres, det, work_rate, nat_fit, inj, cons, imp_m,"
    " loyalty, adaptability, sportsmanship, temperament, controversy, versatility, dirtiness,"
    " rep_current, rep_home, rep_world, rep_bucket, club_reputation,"
    " best_ip_role, best_ip_score, best_oop_role, best_oop_score,"
    " pure_ip_role, pure_ip_score, pure_oop_role, pure_oop_score,"
    " positions, is_gk, pace, acc, sta, jmp, attr_vec, pos_tuple, dev_inputs, skill_ids"
)
_SAVE_DB_INSERT_PH = ",".join("?" for _ in _SAVE_DB_INSERT_COLS.split(","))
_COLS = tuple(c.strip() for c in _SAVE_DB_INSERT_COLS.split(","))
_IDX_AGE = _COLS.index("age")
_IDX_DEV = _COLS.index("dev_pct")
_IDX_SUMMARY = _COLS.index("best_ip_role")
_IDX_ATTR = _COLS.index("attr_vec")

_SUMMARY_COLS = (
    "best_ip_role", "best_ip_score", "best_oop_role", "best_oop_score",
    "pure_ip_role", "pure_ip_score", "pure_oop_role", "pure_oop_score", "positions", "is_gk",
)
_EMPTY_SUMMARY = (None,) * len(_SUMMARY_COLS)

_GROUP_COLUMNS = {
    "development": ("dev_pct", "proj_ca", "ga_dev_pct"),
    "position": ("positions", "is_gk"),
    **{key: (key + "_role", key + "_score") for key in ("best_ip", "best_oop", "pure_ip", "pure_oop")},
}
_COLUMN_GROUP = {col: group for group, cols in _GROUP_COLUMNS.items() for col in cols}

# Bump when imported schema or rating formulas change.
_SAVE_DB_VERSION = "15"
_RATING_DATA_HASH = hashlib.sha256(
    (LOGIC_DIR / "data" / "definitions_fm27.json").read_bytes()
    + (LOGIC_DIR / "data" / "harvestgreen-comparison.json").read_bytes()
    + (LOGIC_DIR / "data" / "fm27_empirical_model.json").read_bytes()
).hexdigest()

IDX_PACE = ATTR_INDEX["Pace"]
IDX_ACC = ATTR_INDEX["Acceleration"]
IDX_STA = ATTR_INDEX["Stamina"]
IDX_JMP = ATTR_INDEX["Jumping Reach"]


def source_key(path: Path, reader: Any = core_analyze.fmsave) -> str:
    st = path.stat()
    return json.dumps([
        _SAVE_DB_VERSION,
        str(path.resolve()),
        st.st_size,
        st.st_mtime_ns,
        st.st_dev,
        st.st_ino,
        getattr(reader, "__version__", ""),
    ])


def _rating_keys(config: dict[str, Any]) -> dict[str, str]:
    return {
        "dwrs_key": json.dumps([_SAVE_DB_VERSION, _RATING_DATA_HASH, config["dwrs"]], sort_keys=True),
        "dev_key": json.dumps([_SAVE_DB_VERSION, config["development"]], sort_keys=True),
    }


def _cache_signatures(config: dict[str, Any]) -> dict[str, str]:
    keys = _rating_keys(config)
    signatures = {"lazy_" + group: keys["dwrs_key"] for group in _GROUP_COLUMNS}
    signatures["lazy_development"] = keys["dev_key"]
    signatures["lazy_position"] = str(int(config["dwrs"].get("min_position_rating", 15)))
    return signatures


def _summary_values(ev: dict[str, Any]) -> tuple[Any, ...]:
    values: list[Any] = []
    for key in ("best_natural_ip", "best_natural_oop", "best_pure_ip", "best_pure_oop"):
        role, score = ev[key] or ("", 0.0)
        values.extend((role, round(score, 1)))
    return (*values, ", ".join(ev["positions"]), int(ev["is_gk"]))


def build_engine(dwrs_cfg: dict[str, Any]) -> DwrsEngine:
    return DwrsEngine(
        LOGIC_DIR / "data" / "definitions_fm27.json",
        LOGIC_DIR / "data" / "harvestgreen-comparison.json",
        rating_mode=str(dwrs_cfg.get("rating_mode", "strict")),
        role_share=float(dwrs_cfg.get("role_share", 0.33)),
        gk_role_share=float(dwrs_cfg.get("gk_role_share", 0.20)),
        key_factor=float(dwrs_cfg.get("key_factor", 1.5)),
        preferable_factor=float(dwrs_cfg.get("preferable_factor", 1.2)),
        cutoff_pp=float(dwrs_cfg.get("cutoff_pp", 4.0)),
        include_hidden_hg=bool(dwrs_cfg.get("include_hidden_hg", True)),
        custom_weights=dwrs_cfg.get("custom_weights"),
        custom_curves=dwrs_cfg.get("custom_curves"),
        custom_role_mods=dwrs_cfg.get("custom_role_mods"),
        custom_role_weights=dwrs_cfg.get("custom_role_weights"),
        pos_familiarity_boost=float(dwrs_cfg.get("pos_familiarity_boost", 0.0)),
        pos_familiarity_scope=str(dwrs_cfg.get("pos_familiarity_scope", "both")),
        custom_role_familiarity=dwrs_cfg.get("custom_role_familiarity"),
        custom_synergies=dwrs_cfg.get("custom_synergies"),
    )


@lru_cache(maxsize=512)
def _nat_meta(nid: int) -> tuple[str, str, str]:
    return (
        core_analyze.nation_flag(nid),
        core_analyze.nation_label(nid),
        core_analyze.nation_svg_key(nid),
    )


@lru_cache(maxsize=2048)
def _nations_tuple_meta(all_ids: tuple[int, ...]) -> tuple[str, str, str, str, str]:
    if not all_ids:
        return "", "", "", "", ""
    flags: list[str] = []
    codes: list[str] = []
    keys: list[str] = []
    search_parts: list[str] = []
    for nid in all_ids:
        flag, lbl, key = _nat_meta(nid)
        flags.append(flag)
        codes.append(lbl)
        keys.append(key)
        search_parts.append(lbl)
        search_parts.append(key)
    return (
        ", ".join(flags),
        ", ".join(codes),
        ",".join(keys),
        " ".join(search_parts).lower(),
        ",".join(map(str, dict.fromkeys(all_ids))),
    )


@lru_cache(maxsize=4096)
def _ymd_iso(ymd: int) -> str:
    if ymd <= 0:
        return ""
    y = ymd // 10_000
    m = (ymd // 100) % 100
    d = ymd % 100
    return f"{y:04d}-{m:02d}-{d:02d}"


@lru_cache(maxsize=64)
def _trait_bytes(mask: int) -> bytes:
    if mask == 0:
        return b""
    bits: list[int] = []
    rem = mask
    while rem:
        lsb = rem & -rem
        bits.append(lsb.bit_length() - 1)
        rem ^= lsb
    return bytes(bits)


def clear_importer_caches() -> None:
    """Clear bounded importer LRU caches on deep idle trim."""
    _nat_meta.cache_clear()
    _nations_tuple_meta.cache_clear()
    _ymd_iso.cache_clear()
    _trait_bytes.cache_clear()


def _season_stats_py(save: Any, records: Iterable[Any] | None = None) -> dict[int, dict[str, Any]]:
    raw_map: dict[int, dict[str, Any]] = {}
    src = save.player_season_stats() if records is None else records
    for st in src:
        uid = int(st.player_uid)
        entry = raw_map.setdefault(
            uid,
            {
                "caps": 0,
                "ov_apps": 0,
                "ov_mins": 0,
                "ov_goals": 0,
                "ov_assists": 0,
                "ov_r_sum": 0.0,
                "ov_r_wt": 0,
                "ov_r_last": None,
                "cp_apps": 0,
                "cp_mins": 0,
                "cp_goals": 0,
                "cp_assists": 0,
                "cp_r_sum": 0.0,
                "cp_r_wt": 0,
                "cp_r_last": None,
            },
        )
        apps_cnt = int(st.starts or 0) + int(st.substitute_appearances or 0)
        mins_cnt = int(getattr(st, "minutes", 0) or 0)
        rated_cnt = int(getattr(st, "rated_appearances", 0) or 0)
        kind_val = str(getattr(st.kind, "value", st.kind)).lower()
        if kind_val == "international":
            entry["caps"] += apps_cnt
        elif kind_val == "overall":
            entry["ov_apps"] += apps_cnt
            entry["ov_mins"] += mins_cnt
            entry["ov_goals"] += int(st.goals or 0)
            entry["ov_assists"] += int(st.assists or 0)
            if st.average_rating is not None:
                ar = float(st.average_rating)
                if math.isfinite(ar):
                    w = rated_cnt if rated_cnt > 0 else apps_cnt
                    if w > 0:
                        entry["ov_r_sum"] += ar * w
                        entry["ov_r_wt"] += w
                    else:
                        entry["ov_r_last"] = ar
        elif kind_val in ("league", "cup", "continental"):
            entry["cp_apps"] += apps_cnt
            entry["cp_mins"] += mins_cnt
            entry["cp_goals"] += int(st.goals or 0)
            entry["cp_assists"] += int(st.assists or 0)
            if st.average_rating is not None:
                ar = float(st.average_rating)
                if math.isfinite(ar):
                    w = rated_cnt if rated_cnt > 0 else apps_cnt
                    if w > 0:
                        entry["cp_r_sum"] += ar * w
                        entry["cp_r_wt"] += w
                    else:
                        entry["cp_r_last"] = ar

    stats_map: dict[int, dict[str, Any]] = {}
    for uid, e in raw_map.items():
        use_ov = e["ov_apps"] > 0 or e["ov_mins"] > 0
        if use_ov:
            apps, goals, assists = e["ov_apps"], e["ov_goals"], e["ov_assists"]
            avg_r = (e["ov_r_sum"] / e["ov_r_wt"]) if e["ov_r_wt"] > 0 else e["ov_r_last"]
        else:
            apps, goals, assists = e["cp_apps"], e["cp_goals"], e["cp_assists"]
            avg_r = (e["cp_r_sum"] / e["cp_r_wt"]) if e["cp_r_wt"] > 0 else e["cp_r_last"]
        stats_map[uid] = {
            "caps": e["caps"],
            "apps": apps,
            "goals": goals,
            "assists": assists,
            "avg_rating": avg_r,
        }
    return stats_map


def _club_gender_value(club: Any) -> int | None:
    g = getattr(club, "gender", None)
    if g is None:
        return None
    lbl = getattr(getattr(g, "label", None), "name", "")
    if lbl == "MEN":
        return 0
    if lbl == "WOMEN":
        return 1
    raw = getattr(g, "raw", g)
    if not isinstance(raw, bool) and raw in (0, 1):
        return int(raw)
    return None


def _player_gender_code_fields(
    club_uid: int | None,
    loan_parent_uid: int | None,
    hg_club_uids: Iterable[int | None],
    club_genders: dict[int, int],
    team_club_uid: int | None = None,
) -> int:
    found_men = False
    for u in (club_uid, loan_parent_uid, team_club_uid):
        if u is not None:
            g = club_genders.get(u)
            if g == 1:
                return 1
            if g == 0:
                found_men = True
    if found_men:
        return 0
    for u in hg_club_uids:
        if u is not None:
            g = club_genders.get(u)
            if g == 1:
                return 1
            if g == 0:
                found_men = True
    return 0 if found_men else -1


_RELEASE_CLAUSE_LABELS: dict[int, tuple[str, int]] = {
    0: ("Min Fee Release", 0),
    55: ("Active Relegation Release", 0),
    16: ("Foreign Clubs Release", 1),
    17: ("Higher Division Release", 1),
    18: ("Domestic Clubs Release", 1),
    27: ("Champions League Release", 1),
    31: ("Continental Competition Release", 1),
    1: ("Relegation Release", 2),
    2: ("Non-Promotion Release", 2),
}
_RELEASE_CLAUSE_NAME_TO_RAW: dict[str, int] = {
    "MINIMUM_FEE_RELEASE": 0,
    "RELEGATION_RELEASE": 1,
    "NON_PROMOTION_RELEASE": 2,
    "MINIMUM_FEE_RELEASE_FOREIGN": 16,
    "MINIMUM_FEE_RELEASE_DOMESTIC_HIGHER_DIVISION": 17,
    "MINIMUM_FEE_RELEASE_DOMESTIC": 18,
    "MINIMUM_FEE_RELEASE_CHAMPIONS_LEAGUE": 27,
    "MINIMUM_FEE_RELEASE_CONTINENTAL": 31,
    "ACTIVE_RELEGATION_RELEASE": 55,
}


def _extract_release_clause(contract: Any) -> tuple[int | None, str]:
    if contract is None:
        return None, ""
    clauses = getattr(contract, "clauses", None)
    if not clauses:
        return None, ""
    universal: list[int] = []
    scoped: list[int] = []
    info_entries: list[tuple[int, str, int]] = []
    for cl in clauses:
        val = getattr(cl, "value", None)
        if not isinstance(val, (int, float)) or val <= 0:
            continue
        kind = getattr(cl, "kind", None)
        lbl = getattr(kind, "label", None)
        lname = getattr(lbl, "name", "") if lbl is not None else ""
        raw = _RELEASE_CLAUSE_NAME_TO_RAW.get(lname)
        if raw is None:
            raw_cand = getattr(kind, "raw", None)
            if isinstance(raw_cand, int) and raw_cand in _RELEASE_CLAUSE_LABELS:
                raw = raw_cand
        if raw is None:
            continue
        disp, prio = _RELEASE_CLAUSE_LABELS[raw]
        ival = int(val)
        info_entries.append((prio, disp, ival))
        if prio == 0:
            universal.append(ival)
        elif prio == 1:
            scoped.append(ival)
    if universal:
        rc_num: int | None = min(universal)
    elif scoped:
        rc_num = min(scoped)
    else:
        rc_num = None
    info_entries.sort(key=lambda t: (t[0], t[2], t[1]))
    info_str = "|".join(f"{disp}={ival}" for _, disp, ival in info_entries)
    return rc_num, info_str


def _player_db_rows_py(
    players: Iterable[Any],
    stats_by_uid: dict[int, dict[str, Any]],
    club_genders: dict[int, int] | None = None,
) -> Iterator[tuple]:
    player_attr_vec = DwrsEngine.player_attr_vec
    player_pos_tuple = DwrsEngine.player_pos_tuple
    genders = club_genders or {}
    for p in players:
        save_uid = int(p.uid)
        uid = player_export_id(p)
        club_raw = p.club_name or ""
        club = club_raw or "Free Agent"
        club_uid = p.club_uid
        is_free = (not club_raw) or (club_uid is None) or (int(club_uid) < 0)

        prim_id = getattr(p, "nation_id", None)
        sec_ids = getattr(p, "second_nation_ids", ()) or ()
        all_nat_ids = tuple(([int(prim_id)] if prim_id is not None else []) + [
            int(n) for n in sec_ids if n is not None and n != prim_id
        ])
        nat_flags_s, nat_code_s, nat_keys_s, nat_search_s, nat_ids_s = _nations_tuple_meta(all_nat_ids)

        contract = p.contract
        wage_wk = int(contract.wage) if (contract is not None and contract.wage is not None) else 0
        cend = contract.end if contract is not None else None
        squad_status = ""
        if contract is not None and getattr(contract, "squad_status", None) is not None:
            lbl = getattr(contract.squad_status, "label", None)
            if lbl is not None and getattr(lbl, "name", "UNKNOWN") != "UNKNOWN":
                squad_status = lbl.name.replace("_", " ").title()

        raw_val = p.transfer_value
        val_num = int(raw_val) if isinstance(raw_val, (int, float)) else -1
        rc_num, rc_info = _extract_release_clause(contract)

        st = stats_by_uid.get(save_uid)
        avg_r = round(float(st["avg_rating"]), 2) if (st and st.get("avg_rating") is not None) else None
        pers = p.personality
        raw_attrs = p.attributes
        ab = p.ability
        bdate = getattr(p, "birth_date", None)
        age_i = p.age
        ca_i = max(0, min(65535, int(ab.current)))
        pa_raw = max(-1, min(32767, int(ab.potential))) if ab.potential is not None else -1
        pc_raw = max(-32767, min(32767, int(ab.potential_range_code))) if ab.potential_range_code is not None else -32768
        pers_known = 1 if pers is not None else 0
        prof_i = max(0, min(255, int(pers.professionalism) if pers is not None else 10))
        amb_i = max(0, min(255, int(pers.ambition) if pers is not None else 10))
        pres_i = max(0, min(255, int(pers.pressure) if pers is not None else 10))
        det_i = max(0, min(255, int(raw_attrs.determination) if raw_attrs is not None else 10))
        wr_i = max(0, min(255, int(raw_attrs.work_rate) if raw_attrs is not None else 10))
        nf_i = max(0, min(255, int(raw_attrs.natural_fitness) if raw_attrs is not None else 10))
        inj_i = max(0, min(255, int(raw_attrs.injury_proneness) if raw_attrs is not None else 10))
        cons_i = max(0, min(255, int(raw_attrs.consistency) if raw_attrs is not None else 10))
        imp_i = max(0, min(255, int(raw_attrs.important_matches) if raw_attrs is not None else 10))
        inputs = (
            ca_i, pa_raw, pc_raw, age_i if age_i is not None else -1, pers_known,
            prof_i, amb_i, pres_i, det_i, wr_i, nf_i, inj_i, cons_i, imp_i,
        )
        vec = bytes(player_attr_vec(p))
        pos = bytes(player_pos_tuple(p))
        name = p.name or ""
        on_loan = bool(getattr(p, "on_loan", False))
        loan_parent_raw = getattr(p, "loan_parent_club_uid", None)
        if loan_parent_raw is None and on_loan and contract is not None:
            loan_parent_raw = getattr(contract, "club_uid", None)
        loan_parent_uid = int(loan_parent_raw) if loan_parent_raw is not None else None
        hg_clubs = getattr(p, "home_grown_club_uids", ()) or ()
        rep = getattr(p, "reputation", None)
        rep_curr = int(rep.current) if getattr(rep, "current", None) is not None else None
        rep_home = int(rep.home) if getattr(rep, "home", None) is not None else None
        rep_world = int(rep.world) if getattr(rep, "world", None) is not None else None
        rep_bucket = int(rep.bucket) if getattr(rep, "bucket", None) is not None else None
        club_rep_raw = getattr(p, "club_reputation", None)
        club_rep = int(club_rep_raw) if club_rep_raw is not None else None
        gender = _player_gender_code_fields(
            club_uid, loan_parent_uid, hg_clubs, genders, getattr(p, "team_club_uid", None)
        )
        yield (
            uid, save_uid, name, name.lower(), age_i, bdate.isoformat() if bdate is not None else "",
            club, club.lower(), club_uid, int(is_free), gender, nat_flags_s, nat_code_s,
            nat_keys_s, nat_search_s, nat_ids_s,
            ",".join(map(str, getattr(p, "home_grown_nation_ids", ()) or ())),
            ",".join(map(str, hg_clubs)),
            int(getattr(p, "height_cm", 0) or 0), int(getattr(p, "left_foot", 0) or 0),
            int(getattr(p, "right_foot", 0) or 0), int(on_loan), loan_parent_uid,
            val_num, rc_num, rc_info, wage_wk, wage_wk * 52, cend.isoformat() if cend is not None else "", squad_status,
            int(st["caps"]) if st else 0, int(st["apps"]) if st else 0,
            int(st["goals"]) if st else 0, int(st["assists"]) if st else 0, avg_r,
            ca_i, pa_raw, max(0, pa_raw - ca_i), None, None, None,
            prof_i, amb_i, pres_i, det_i, wr_i, nf_i, inj_i, cons_i, imp_i,
            int(pers.loyalty) if pers is not None else 10, int(pers.adaptability) if pers is not None else 10,
            int(pers.sportsmanship) if pers is not None else 10, int(pers.temperament) if pers is not None else 10,
            int(pers.controversy) if pers is not None else 10, int(raw_attrs.versatility) if raw_attrs is not None else 10,
            int(raw_attrs.dirtiness) if raw_attrs is not None else 10,
            rep_curr, rep_home, rep_world, rep_bucket, club_rep,
            *_EMPTY_SUMMARY,
            vec[IDX_PACE], vec[IDX_ACC], vec[IDX_STA], vec[IDX_JMP], vec, pos, _PACK_DEV_14H(*inputs),
            bytes(t.raw for t in p.traits) if getattr(p, "trait_bits", None) is not None else None,
        )


def _with_precomputed_groups(rows: Iterable[tuple], config: dict[str, Any]) -> Iterator[tuple]:
    """Compute Dev% + Positions + Best/Pure IP/OOP summaries BEFORE building SQLite indexes."""
    from parallel_eval import PlayerSlab
    from rust_bridge import HAS_RUST_CORE, eval_groups_rust

    engine = build_engine(config["dwrs"])
    minimum = int(config["dwrs"].get("min_position_rating", 15))
    development = config["development"]
    roles = engine.valid_roles
    n_roles = len(roles)
    all_groups = set(_GROUP_COLUMNS)
    it = iter(rows)
    while batch := list(islice(it, 4096)):
        if HAS_RUST_CORE:
            slab = PlayerSlab.from_cursor(
                "",
                len(batch),
                ((i + 1, row[_IDX_AGE], row[_IDX_ATTR], row[_IDX_ATTR + 1], row[_IDX_ATTR + 2]) for i, row in enumerate(batch)),
            )
            dev, pos, summaries = eval_groups_rust(slab, None, engine, development, all_groups, minimum)
            for i, row in enumerate(batch):
                if row[_IDX_AGE] is not None and dev[3 * i] >= 0.0:
                    dev_vals = (dev[3 * i], dev[3 * i + 1], dev[3 * i + 2])
                else:
                    dev_vals = (None, None, None)
                summary: list[Any] = []
                j8 = 8 * i
                for j in (j8, j8 + 2, j8 + 4, j8 + 6):
                    ri = summaries[j]
                    summary.extend((roles[ri], round(summaries[j + 1] * 0.1, 1)) if ri < n_roles else ("", 0.0))
                summary.extend((decode_pos_mask(pos[2 * i]), int(pos[2 * i + 1])))
                yield (*row[:_IDX_DEV], *dev_vals, *row[_IDX_DEV + 3:_IDX_SUMMARY], *summary, *row[_IDX_SUMMARY + len(_SUMMARY_COLS):])
        else:
            for row in batch:
                attrs, positions, packed = row[_IDX_ATTR:_IDX_ATTR + 3]
                summary_t = _summary_values(engine.evaluate_player_vec(attrs, positions, minimum, include_all_roles=False))
                if row[_IDX_AGE] is not None:
                    proj = compute_development_from_inputs(
                        struct.unpack("<14h", packed), development, is_gk=is_gk_pos_tuple(positions)
                    )
                    dev_vals = (proj.dev_probability, proj.ga_dev_probability, proj.projected_ca)
                else:
                    dev_vals = (None, None, None)
                yield (*row[:_IDX_DEV], *dev_vals, *row[_IDX_DEV + 3:_IDX_SUMMARY], *summary_t, *row[_IDX_SUMMARY + len(_SUMMARY_COLS):])


def _rust_import_rows_and_count(
    save: Any,
    clubs: list[Any],
    club_genders: dict[int, int],
    include_stats: bool,
    config: dict[str, Any],
) -> tuple[Iterator[tuple], int]:
    """Decode game_db + season stats + derived ratings in Rust, returning (row_iter, count)."""
    from fmsave._layouts import (
        ContractLayout,
        PersonBlockLayout,
        PlayerRecordLayout,
        SeasonStatsLayout,
        find_layout,
    )
    from fmsave.models.contracts import SquadStatus
    from fmsave.readers._common import GAME_DB_SECTION, SPAN_REGION
    from parallel_eval import PlayerSlab
    from rust_bridge import (
        HAS_RUST_CORE,
        PLAYER_ROW_STRUCT,
        check_save_parser_compatibility,
        decode_save_players_rust,
        decode_season_stats_rust,
        eval_groups_rust,
        pack_save_layout_blob,
    )

    if not HAS_RUST_CORE:
        raise RuntimeError("Rust core unavailable")
    info = save.info
    compat = check_save_parser_compatibility(core_analyze.fmsave, info)
    if not compat.get("compatible"):
        raise RuntimeError(compat.get("detail") or "Rust save decoder incompatible")

    schema = info.section_schemas.get(GAME_DB_SECTION)
    build = info.build
    p_lay = find_layout(PlayerRecordLayout, GAME_DB_SECTION, schema, build).layout
    per_lay = find_layout(PersonBlockLayout, GAME_DB_SECTION, schema, build).layout
    c_lay = find_layout(ContractLayout, GAME_DB_SECTION, schema, build).layout
    s_lay = find_layout(SeasonStatsLayout, SPAN_REGION, None, build).layout
    layout_blob = pack_save_layout_blob(p_lay, per_lay, c_lay)

    ctx = save._context
    club_idx = ctx.club_index()
    name_pools = ctx.name_pools()
    stats_by_pindex: dict[int, tuple[int, int, int, int, float | None]] = (
        decode_season_stats_rust(save, s_lay) if include_stats else {}
    )
    with ctx.section(GAME_DB_SECTION) as game_db:
        rows_b, var_b, attr_b, pos_b, dev_b, age_b, dense_b, count = decode_save_players_rust(
            game_db, name_pools, layout_blob, info.game_date, club_idx
        )

    # Run vectorized group evaluation ONCE in memory across the contiguous slabs (~19ms for 123k)
    engine = build_engine(config["dwrs"])
    minimum = int(config["dwrs"].get("min_position_rating", 15))
    roles = engine.valid_roles
    n_roles = len(roles)
    row_ids = array("I", range(1, count + 1))
    slab = PlayerSlab(
        source_key="",
        count=count,
        max_row_id=count,
        row_ids=row_ids,
        row_id_contiguous=True,
        row_id_to_idx=None,
        attr_buf=attr_b,
        pos_buf=pos_b,
        dev_buf=dev_b,
        age_known=age_b,
        dense_attr=dense_b,
    )
    dev_arr, pos_arr, sum_arr = eval_groups_rust(
        slab, None, engine, config["development"], set(_GROUP_COLUMNS), minimum
    )

    # Club lookup (with affiliate registration check matching PlayerDecoder.team_fields)
    club_by_uid: dict[int, tuple[str, str, int | None]] = {}
    for c in clubs:
        cuid = int(c.uid)
        cname = c.name or ""
        crep = getattr(c, "reputation", None)
        club_by_uid[cuid] = (cname, cname.lower(), int(crep) if crep is not None else None)
    squad_labels = {
        int(m.value): m.name.replace("_", " ").title()
        for m in SquadStatus
        if int(m.value) >= 0
    }

    var_mv = memoryview(var_b)

    def _iter_rows() -> Iterator[tuple]:
        empty_stats = (0, 0, 0, 0, None)
        MISSING = 0xFFFFFFFF
        _nat_meta_fn = _nations_tuple_meta
        _ymd_fn = _ymd_iso
        _trait_fn = _trait_bytes
        _pos_fn = decode_pos_mask
        _u32 = _UNPACK_U32
        _i32 = _UNPACK_I32
        _stats_get = stats_by_pindex.get
        _club_get = club_by_uid.get
        _sq_get = squad_labels.get
        for i, rec in enumerate(PLAYER_ROW_STRUCT.iter_unpack(memoryview(rows_b))):
            (
                trait_bits, rc_num_raw, export_id, save_uid, pindex,
                club_uid_raw, loan_parent_raw, val_num, wage_wk,
                birth_ymd, contract_end_ymd, ca_i, pa_val, pc_raw,
                nation_id_raw, rep_curr, rep_home, rep_world,
                name_off, name_len, rc_info_off, rc_info_len,
                sec_nat_off, hg_nat_off, hg_club_off, age_i,
                sec_nat_cnt, hg_nat_cnt, hg_club_cnt, height_cm,
                squad_status_raw, rep_bucket, left_foot, right_foot,
                on_loan, pers_known, has_traits, prof_i, amb_i, pres_i,
                det_i, wr_i, nf_i, inj_i, cons_i, imp_i,
                loyalty_i, adapt_i, sport_i, temper_i, controv_i, vers_i, dirt_i,
            ) = rec

            name = var_b[name_off:name_off + name_len].decode("utf-8", errors="replace") if name_len else ""
            rc_info = var_b[rc_info_off:rc_info_off + rc_info_len].decode("utf-8", errors="replace") if rc_info_len else ""

            if club_uid_raw == MISSING:
                club_uid = None
                club_name = "Free Agent"
                club_l = "free agent"
                club_rep = None
                is_free = 1
            else:
                club_uid = club_uid_raw
                cinfo = _club_get(club_uid)
                if cinfo is not None and cinfo[0]:
                    club_name, club_l, club_rep = cinfo
                    is_free = 0
                else:
                    club_name = "Free Agent"
                    club_l = "free agent"
                    club_rep = cinfo[2] if cinfo is not None else None
                    is_free = 1

            loan_parent_uid = None if loan_parent_raw == MISSING else loan_parent_raw

            sec_list = [
                _u32(var_mv, sec_nat_off + k * 4)[0]
                for k in range(sec_nat_cnt)
            ] if sec_nat_cnt else ()
            if nation_id_raw != MISSING:
                prim = nation_id_raw
                all_nat_ids = (prim,) if not sec_list else tuple([prim] + [n for n in sec_list if n != prim])
            else:
                all_nat_ids = tuple(sec_list)
            nat_flags_s, nat_code_s, nat_keys_s, nat_search_s, nat_ids_s = _nat_meta_fn(all_nat_ids)

            hg_nats_s = (
                ",".join(str(_u32(var_mv, hg_nat_off + k * 4)[0]) for k in range(hg_nat_cnt))
                if hg_nat_cnt else ""
            )
            if hg_club_cnt:
                hg_club_vals = [
                    None if (v := _i32(var_mv, hg_club_off + k * 4)[0]) < 0 else v
                    for k in range(hg_club_cnt)
                ]
                hg_clubs_s = ",".join("None" if v is None else str(v) for v in hg_club_vals)
            else:
                hg_club_vals = ()
                hg_clubs_s = ""

            gender = _player_gender_code_fields(club_uid, loan_parent_uid, hg_club_vals, club_genders)
            caps, apps, goals, assists, avg_r = _stats_get(pindex, empty_stats)
            squad_status = _sq_get(squad_status_raw, "") if squad_status_raw != 0xFFFF else ""

            age_out = None if age_i < 0 else age_i
            if age_out is not None and dev_arr is not None and dev_arr[3 * i] >= 0.0:
                d_off = 3 * i
                dp, gdp, pca = dev_arr[d_off], dev_arr[d_off + 1], dev_arr[d_off + 2]
            else:
                dp = gdp = pca = None

            j8 = 8 * i
            bip_ri = sum_arr[j8]
            boop_ri = sum_arr[j8 + 2]
            pip_ri = sum_arr[j8 + 4]
            poop_ri = sum_arr[j8 + 6]

            o54 = i * 54
            o14 = i * 14
            o28 = i * 28
            a54 = attr_b[o54:o54 + 54]
            p14 = pos_b[o14:o14 + 14]
            d28 = dev_b[o28:o28 + 28]

            yield (
                export_id, save_uid, name, name.lower(), age_out, _ymd_fn(birth_ymd),
                club_name, club_l, club_uid, is_free, gender, nat_flags_s, nat_code_s,
                nat_keys_s, nat_search_s, nat_ids_s, hg_nats_s, hg_clubs_s,
                height_cm, left_foot, right_foot, on_loan, loan_parent_uid,
                val_num, None if rc_num_raw < 0 else rc_num_raw, rc_info, wage_wk, wage_wk * 52,
                _ymd_fn(contract_end_ymd), squad_status,
                caps, apps, goals, assists, avg_r,
                ca_i, pa_val, max(0, pa_val - ca_i), dp, gdp, pca,
                prof_i, amb_i, pres_i, det_i, wr_i, nf_i, inj_i, cons_i, imp_i,
                loyalty_i, adapt_i, sport_i, temper_i, controv_i, vers_i, dirt_i,
                None if rep_curr == MISSING else rep_curr,
                None if rep_home == MISSING else rep_home,
                None if rep_world == MISSING else rep_world,
                None if (rep_bucket == 0xFFFF or rep_bucket < 0) else rep_bucket,
                club_rep,
                roles[bip_ri] if bip_ri < n_roles else "", round(sum_arr[j8 + 1] * 0.1, 1) if bip_ri < n_roles else 0.0,
                roles[boop_ri] if boop_ri < n_roles else "", round(sum_arr[j8 + 3] * 0.1, 1) if boop_ri < n_roles else 0.0,
                roles[pip_ri] if pip_ri < n_roles else "", round(sum_arr[j8 + 5] * 0.1, 1) if pip_ri < n_roles else 0.0,
                roles[poop_ri] if poop_ri < n_roles else "", round(sum_arr[j8 + 7] * 0.1, 1) if poop_ri < n_roles else 0.0,
                _pos_fn(pos_arr[2 * i]), int(pos_arr[2 * i + 1]),
                a54[IDX_PACE], a54[IDX_ACC], a54[IDX_STA], a54[IDX_JMP], a54, p14, d28,
                _trait_fn(trait_bits) if has_traits else None,
            )

    return _iter_rows(), count


def _write_save_db(rows: Iterable[tuple], meta: dict[str, Any], path: Path, database: Path, reader: Any) -> None:
    import tempfile
    with tempfile.NamedTemporaryFile(dir=database.parent, prefix="save-", suffix=".db", delete=False) as f:
        staging = Path(f.name)
    try:
        with closing(sqlite3.connect(staging)) as conn:
            conn.execute("PRAGMA page_size = 8192")
            conn.execute("PRAGMA cache_size = -65536")
            conn.execute("PRAGMA temp_store = MEMORY")
            conn.execute("PRAGMA journal_mode = OFF")
            conn.execute("PRAGMA synchronous = OFF")
            conn.executescript(_SAVE_DB_SCHEMA)
            conn.executemany(f"INSERT INTO players ({_SAVE_DB_INSERT_COLS}) VALUES ({_SAVE_DB_INSERT_PH})", rows)
            for sql in _SAVE_DB_INDEXES:
                conn.execute(sql)
            conn.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
            conn.commit()
        if source_key(path, reader) != meta["source_key"]:
            raise OSError(f"Save changed during import: {path}")
        staging.replace(database)
    finally:
        staging.unlink(missing_ok=True)


def _try_rust_direct_sqlite_import(
    save: Any,
    p: Path,
    expected_key: str,
    include_stats: bool,
    config: dict[str, Any],
    database: Path,
    reader: Any,
) -> tuple[Any, int, int | None, str, int | None, str]:
    """Tier 1+2+3 fast path: concurrent Rust clubs + AVX2/NEON players + stats + direct SQLite write."""
    import tempfile
    from fmsave._container import read_chosen_region_frames, region_frame_heads
    from fmsave._layouts import (
        FULL_SAVE_MINIMUM_GAME_DB_BYTES,
        ContractLayout,
        PersonBlockLayout,
        PlayerRecordLayout,
        SaveSummaryLayout,
        SeasonStatsLayout,
        find_layout,
    )
    from fmsave._save import read_structured_summary
    from fmsave.models.contracts import SquadStatus
    from fmsave.readers._common import GAME_DB_SECTION, SAVE_SUMMARY_SECTION, SPAN_REGION
    from fmsave.readers.clubs import find_club_layouts
    from rust_bridge import (
        HAS_RUST_CORE,
        check_save_parser_compatibility,
        import_save_direct_rust,
        pack_club_layouts_blob,
        pack_save_layout_blob,
        pack_season_layout_blob,
        pack_write_extras_blob,
    )

    if not HAS_RUST_CORE:
        raise RuntimeError("Rust core unavailable")
    info = save.info
    compat = check_save_parser_compatibility(core_analyze.fmsave, info)
    if not compat.get("compatible"):
        raise RuntimeError(compat.get("detail") or "Rust save decoder incompatible")

    schema = info.section_schemas.get(GAME_DB_SECTION)
    build = info.build
    p_lay = find_layout(PlayerRecordLayout, GAME_DB_SECTION, schema, build).layout
    per_lay = find_layout(PersonBlockLayout, GAME_DB_SECTION, schema, build).layout
    c_lay = find_layout(ContractLayout, GAME_DB_SECTION, schema, build).layout
    club_lays = find_club_layouts(schema, build)
    save_blob = pack_save_layout_blob(p_lay, per_lay, c_lay)
    club_blob = pack_club_layouts_blob(club_lays, FULL_SAVE_MINIMUM_GAME_DB_BYTES)

    season_frames_blob = b""
    season_layout_blob = b""
    if include_stats:
        s_lay = find_layout(SeasonStatsLayout, SPAN_REGION, None, build).layout
        season_layout_blob = pack_season_layout_blob(s_lay)
        hdr = b"\x03\x01tad." + struct.pack("<H", int(s_lay.section_schema))
        idx = save._container_index
        spans = [sp for sp, hd in region_frame_heads(idx, SPAN_REGION, len(hdr)) if hd == hdr]
        if not spans:
            raise RuntimeError("Missing season-statistics frame")
        frames = list(read_chosen_region_frames(idx, SPAN_REGION, spans))
        season_frames_blob = struct.pack("<I", len(frames)) + b"".join(
            struct.pack("<I", len(f)) + f for f in frames
        )

    ctx = save._context
    managed_db_id_hint: int | None = None
    managed_uid_override: int | None = None
    hint = _fast_managed_db_id_hint(save)
    if hint is not None:
        managed_db_id_hint = hint[0]

    if managed_db_id_hint is None:
        # Non-FM27, unemployed, or multi-manager career: use fmsave managed_clubs() as safe fallback
        mc = save.managed_clubs()
        if mc:
            managed_uid_override = int(mc[0].club_uid)

    engine = build_engine(config["dwrs"])
    minimum = int(config["dwrs"].get("min_position_rating", 15))
    nations_map = {
        int(nid): _nat_meta(int(nid))
        for nid in core_analyze.NATION_CODES.keys()
    }
    squad_labels = {
        int(m.value): m.name.replace("_", " ").title()
        for m in SquadStatus
        if int(m.value) >= 0
    }
    base_meta = [
        ("source_key", expected_key),
        ("save_path", str(p)),
        ("save_name", p.name),
        ("game", str(info.game)),
        ("build", str(info.build)),
        ("game_date", str(info.game_date)),
        ("stats_ready", "1" if include_stats else "0"),
        ("parser_used", "rust"),
        *((k, str(v)) for k, v in _cache_signatures(config).items()),
    ]
    extras_blob = pack_write_extras_blob(
        nations_map,
        engine.valid_roles,
        squad_labels,
        (IDX_PACE, IDX_ACC, IDX_STA, IDX_JMP),
        base_meta,
    )

    with tempfile.NamedTemporaryFile(dir=database.parent, prefix="save-", suffix=".db", delete=False) as f:
        staging = Path(f.name)
    try:
        # Hold game_db loan FIRST so name_pools() reuses the already-decompressed buffer (0 double decompress!)
        with ctx.section(GAME_DB_SECTION) as game_db:
            name_pools = ctx.name_pools()
            count, managed_uid, club_name, nation_id = import_save_direct_rust(
                game_db,
                name_pools,
                save_blob,
                club_blob,
                season_frames_blob,
                season_layout_blob,
                info.game_date,
                engine,
                config["development"],
                minimum,
                extras_blob,
                staging,
                managed_db_id_hint=managed_db_id_hint,
                managed_uid_override=managed_uid_override,
            )
        if source_key(p, reader) != expected_key:
            raise OSError(f"Save changed during import: {p}")
        staging.replace(database)
    finally:
        staging.unlink(missing_ok=True)

    return info, count, managed_uid, club_name, nation_id, "rust"


def import_save(
    p: Path,
    expected_key: str,
    include_stats: bool,
    config: dict[str, Any],
    database: Path,
    reader: Any = core_analyze.fmsave,
    *,
    parser_mode: str | None = None,
) -> tuple[Any, int, int | None, str, int | None, str]:
    """Import save into staging SQLite DB with precomputed ratings/dev.

    Returns (save_info, player_count, managed_club_uid, managed_club_name, managed_nation_id, used_parser).
    """
    req_mode = str(parser_mode or config.get("save_parser_mode") or "rust").strip().lower()
    if req_mode not in ("rust", "python"):
        req_mode = "rust"

    used_parser = "python"
    rows_iter: Iterable[tuple]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with core_analyze.open_save_in_memory(p, reader) as save:
            info = save.info
            can_try_rust = (
                req_mode == "rust"
                and hasattr(save, "_context")
                and hasattr(save, "_container_index")
            )
            if can_try_rust:
                try:
                    return _try_rust_direct_sqlite_import(
                        save, p, expected_key, include_stats, config, database, reader
                    )
                except OSError:
                    raise
                except Exception:
                    pass

            managed = save.managed_clubs()
            managed_uid = managed[0].club_uid if managed else None
            clubs = list(save.clubs())
            club_genders = {
                int(c.uid): g for c in clubs if (g := _club_gender_value(c)) is not None
            }
            club = next((c for c in clubs if c.uid == managed_uid), None)
            club_name = club.name if club is not None else ""
            nation_id = getattr(club, "nation_id", None)

            if can_try_rust:
                try:
                    rows_iter, count = _rust_import_rows_and_count(
                        save, clubs, club_genders, include_stats, config
                    )
                    used_parser = "rust"
                except Exception:
                    can_try_rust = False

            if not can_try_rust:
                players = save.players()
                count = len(players)
                stats_map = _season_stats_py(save) if include_stats else {}
                base_rows = _player_db_rows_py(players, stats_map, club_genders)
                rows_iter = _with_precomputed_groups(base_rows, config) if count >= 500 else base_rows
                used_parser = "python"

    meta = {
        "source_key": expected_key,
        "save_path": str(p),
        "save_name": p.name,
        "game": info.game,
        "build": info.build,
        "game_date": str(info.game_date),
        "managed_club_uid": "" if managed_uid is None else str(managed_uid),
        "managed_club_name": club_name,
        "managed_club_nation_id": "" if nation_id is None else str(nation_id),
        "player_count": str(count),
        "stats_ready": "1" if include_stats else "0",
        "parser_used": used_parser,
        **_cache_signatures(config),
    }
    _write_save_db(rows_iter, meta, p, database, reader)
    return info, count, managed_uid, club_name, nation_id, used_parser


def _safe_source_key_matches(path: Path, expected_source_key: str, reader: Any = core_analyze.fmsave) -> bool:
    try:
        return bool(path.is_file() and source_key(path, reader) == expected_source_key)
    except OSError:
        return False


def _pack_raw_stats_records(by_uid_recs: dict[int, list[Any]]) -> tuple[array, array, int]:
    """Pack per-UID season stat record lists into the 56-field u16 matrix for store.attach_stats_raw()."""
    from compact_store import RAW_STATS_FIELDS

    # Paired attempt/completed groups that must scale together if attempt exceeds u16 (preserves exact % & shares)
    _RATIO_GROUPS: tuple[tuple[int, ...], ...] = (
        (16, 17, 18),              # shots, shots_on_target, shots_outside_box
        (23, 24, 25, 26, 27),      # passes_att, passes_comp, prog_pass, key_pass, op_key_pass
        (28, 29, 30, 31),          # crosses_att/comp, op_crosses_att/comp
        (32, 33, 34),              # tackles_att/comp, key_tackles
        (36, 37),                  # pressures_att/comp
        (41, 42, 43),              # aerials_att, headers_won, key_headers
    )

    uids_arr = array("q")
    fields_arr = array("H")
    for uid, chosen in by_uid_recs.items():
        if not chosen:
            continue
        mins_tot = sum(int(getattr(r, "minutes", 0) or 0) for r in chosen)
        apps_tot = sum(
            int(getattr(r, "starts", 0) or 0) + int(getattr(r, "substitute_appearances", 0) or 0)
            for r in chosen
        )
        if mins_tot <= 0 and apps_tot <= 0:
            continue
        row = [0] * 56
        r_sum_x10 = 0.0
        r_cnt = 0
        for rec in chosen:
            for fi, fname in enumerate(RAW_STATS_FIELDS):
                if fname == "_rating_sum":
                    continue
                val = getattr(rec, fname, None)
                if val is None and fname == "non_penalty_expected_goals":
                    val = getattr(rec, "expected_goals", None)
                if val is None:
                    continue
                if fi in (13, 14, 15, 49):
                    try:
                        fv = float(val)
                        if math.isfinite(fv):
                            row[fi] += int(round(fv * 100.0))
                    except (TypeError, ValueError):
                        pass
                elif fi == 54:
                    try:
                        fv = float(val)
                        if math.isfinite(fv):
                            row[fi] += int(round(fv * 10.0))
                    except (TypeError, ValueError):
                        pass
                else:
                    try:
                        row[fi] += int(val)
                    except (TypeError, ValueError):
                        pass
            ar = getattr(rec, "average_rating", None)
            ra = int(getattr(rec, "rated_appearances", 0) or 0)
            rec_apps = int(getattr(rec, "starts", 0) or 0) + int(getattr(rec, "substitute_appearances", 0) or 0)
            r_w = ra if ra > 0 else rec_apps
            if ar is not None and r_w > 0:
                try:
                    ar_f = float(ar)
                    # Reject non-positive / out-of-range ratings (e.g. sparse 0.0) so weighted avg_rating isn't poisoned
                    if math.isfinite(ar_f) and 0.0 < ar_f <= 10.0:
                        r_sum_x10 += ar_f * 10.0 * r_w
                        r_cnt += r_w
                except (TypeError, ValueError):
                    pass

        # If career minutes exceeds u16 (65,535m ~= 728 full games), scale all volume/rate fields together
        # so every per-90 rate & completion % stays exact rather than inflating by minutes clamping.
        if row[0] > 65535:
            scale_m = 65535.0 / float(row[0])
            for fi in range(56):
                if fi in (3, 4):
                    continue
                row[fi] = int(round(row[fi] * scale_m))

        # Preserve exact completion percentages & passing shares if any denominator exceeds u16
        for grp in _RATIO_GROUPS:
            lead = row[grp[0]]
            if lead > 65535:
                sc_g = 65535.0 / float(lead)
                for fi in grp:
                    row[fi] = int(round(row[fi] * sc_g))

        # Preserve exact avg_rating across long multi-season careers without u16 overflow
        if r_cnt > 0 and (r_sum_x10 > 65535.0 or r_cnt > 65535):
            avg_r = r_sum_x10 / (10.0 * r_cnt)
            max_cnt = min(65535, int(65535.0 / max(avg_r * 10.0, 1e-6)))
            r_cnt = max(1, max_cnt)
            r_sum_x10 = min(65535.0, avg_r * 10.0 * r_cnt)
        row[3] = max(0, min(65535, r_cnt))
        row[4] = max(0, min(65535, int(round(r_sum_x10))))
        uids_arr.append(uid)
        for fi, v in enumerate(row):
            if fi == 49:
                fields_arr.append(max(-32768, min(32767, int(v))) & 0xFFFF)
            else:
                fields_arr.append(max(0, min(65535, int(v))))
    return uids_arr, fields_arr, 10


def _extract_raw_stats_py(save: Any, records: Iterable[Any] | None = None) -> tuple[array, array, int]:
    """Python fallback: extract 56-field raw u16 season stats matrix for store.attach_stats_raw()."""
    by_uid: dict[int, dict[str, list[Any]]] = {}
    src = save.player_season_stats() if records is None else records
    for st in src:
        uid = int(getattr(st, "player_uid", 0) or 0)
        if uid <= 0:
            continue
        kind_val = str(getattr(st.kind, "value", st.kind)).lower()
        if kind_val in ("overall", "league", "cup", "continental", "calendar_year_overall"):
            bucket = by_uid.setdefault(uid, {})
            bucket.setdefault(kind_val, []).append(st)

    def _sum_mins(rs: list[Any]) -> int:
        return sum(int(getattr(r, "minutes", 0) or 0) for r in rs)

    def _sum_apps(rs: list[Any]) -> int:
        return sum(
            int(getattr(r, "starts", 0) or 0) + int(getattr(r, "substitute_appearances", 0) or 0)
            for r in rs
        )

    chosen_by_uid: dict[int, list[Any]] = {}
    for uid, kinds in by_uid.items():
        ov = kinds.get("overall") or []
        comp = (kinds.get("league") or []) + (kinds.get("cup") or []) + (kinds.get("continental") or [])
        cyo = kinds.get("calendar_year_overall") or []
        chosen: list[Any] | None = None
        if _sum_mins(ov) > 0:
            chosen = ov
        elif _sum_mins(comp) > 0:
            chosen = comp
        elif _sum_mins(cyo) > 0:
            chosen = cyo
        elif _sum_apps(ov) > 0:
            chosen = ov
        elif _sum_apps(comp) > 0:
            chosen = comp
        elif _sum_apps(cyo) > 0:
            chosen = cyo
        if chosen:
            chosen_by_uid[uid] = chosen
    return _pack_raw_stats_records(chosen_by_uid)


def _compress_stats_bundle(
    u_arr: array,
    f_arr: array,
    rating_scale: int,
    *,
    real_active_count: int | None = None,
    zero_pad_uids: Iterable[int] | None = None,
) -> tuple[bytes, bytes, int, int]:
    """Compress raw stats arrays (~0.3-0.7 MB per season) for low-RAM instant season switching.

    When zero_pad_uids is supplied (UIDs with current-season base stats absent from this season),
    appends explicit 56-zero rows so Rust FmStore never leaks Current Season base apps/goals/avg_rating
    for players who played 0 minutes in the selected past season, while preserving exact cohort math
    and returning the true active player count in tuple element [3].
    """
    real_cnt = int(len(u_arr) if real_active_count is None else real_active_count)
    if zero_pad_uids:
        present = set(u_arr)
        missing = [int(u) for u in zero_pad_uids if int(u) > 0 and int(u) not in present]
        if missing:
            u_out = array("q", u_arr)
            f_out = array("H", f_arr)
            u_out.extend(missing)
            f_out.extend([0] * (len(missing) * 56))
            u_arr, f_arr = u_out, f_out
    return (
        zlib.compress(u_arr.tobytes(), 1) if len(u_arr) else b"",
        zlib.compress(f_arr.tobytes(), 1) if len(f_arr) else b"",
        int(rating_scale),
        real_cnt,
    )


_SEASON_HIST_WIRE_MAGIC = b"FMSH"


def pack_season_history_wire(res: dict[str, Any]) -> bytes:
    """Serialize extract_season_history_bundles() result cleanly for subprocess pipe transport."""
    bundles_z: dict[str, tuple[bytes, bytes, int, int]] = dict(res.get("bundles_z") or {})
    bundle_meta: list[dict[str, Any]] = []
    chunks: list[bytes] = []
    for key, (zu, zf, rsc, cnt) in bundles_z.items():
        zu_b = bytes(zu)
        zf_b = bytes(zf)
        bundle_meta.append({
            "k": str(key),
            "ulen": len(zu_b),
            "flen": len(zf_b),
            "rsc": int(rsc),
            "cnt": int(cnt),
        })
        if zu_b:
            chunks.append(zu_b)
        if zf_b:
            chunks.append(zf_b)
    hdr = json.dumps({
        "years": list(res.get("years") or []),
        "has_history": bool(res.get("has_history")),
        "history_supported": bool(res.get("history_supported", True)),
        "bundles": bundle_meta,
    }, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return _SEASON_HIST_WIRE_MAGIC + struct.pack("<I", len(hdr)) + hdr + b"".join(chunks)


def unpack_season_history_wire(blob: bytes) -> dict[str, Any]:
    """Deserialize pack_season_history_wire() bytes from --season-history-pipe."""
    if not blob or len(blob) < 8 or blob[:4] != _SEASON_HIST_WIRE_MAGIC:
        raise ValueError("Invalid season history wire payload.")
    hdr_len = struct.unpack_from("<I", blob, 4)[0]
    pos = 8 + hdr_len
    if pos > len(blob):
        raise ValueError("Truncated season history wire header.")
    meta = json.loads(blob[8:pos].decode("utf-8"))
    bundles_z: dict[str, tuple[bytes, bytes, int, int]] = {}
    for item in meta.get("bundles") or ():
        ul = int(item.get("ulen") or 0)
        fl = int(item.get("flen") or 0)
        if pos + ul + fl > len(blob):
            raise ValueError("Truncated season history bundle payload.")
        zu = blob[pos : pos + ul]
        pos += ul
        zf = blob[pos : pos + fl]
        pos += fl
        bundles_z[str(item["k"])] = (zu, zf, int(item.get("rsc") or 10), int(item.get("cnt") or 0))
    return {
        "bundles_z": bundles_z,
        "years": list(meta.get("years") or []),
        "has_history": bool(meta.get("has_history")),
        "history_supported": bool(meta.get("history_supported", True)),
    }


def extract_season_history_bundles(
    path: Path,
    expected_source_key: str,
    *,
    reader: Any = core_analyze.fmsave,
) -> dict[str, Any]:
    """Decode archived past seasons + deduplicated All-Seasons totals into compact zlib bundles.

    - Each archived year ('year:YYYY') aggregates club competitive kinds (league + cup + continental),
      deduplicates exact twin archive lines FM27 can emit on mid-season moves, and zero-pads absent
      base-stat players so FmStore never leaks Current Season base stats into past seasons.
    - 'all' sums all archived club-competitive seasons plus any unarchived current-season rows grouped
      per team (preserving transfers/A+B team separation and never double-counting rolling calendar_year_overall).
    - 'current' packs the active season identically to _extract_raw_stats_py for instant switch-back.
    """
    if not _safe_source_key_matches(path, expected_source_key, reader):
        raise ValueError("Reload the save to read historical season statistics for this version.")

    comp_kinds = ("league", "cup", "continental")
    by_year_uid: dict[int, dict[int, list[Any]]] = {}
    all_by_uid: dict[int, list[Any]] = {}
    player_max_yr: dict[int, int] = {}
    max_hist_yr = 0
    # Per-(uid, yr) archived rows kept briefly to build tight latest-year dedup signatures
    archived_rows_by_uid_yr: dict[tuple[int, int], list[Any]] = {}
    seen_archive_exact: set[tuple[Any, ...]] = set()
    cur_recs: list[Any] = []
    hist_supported = True

    def _opt_int(obj: Any, attr: str) -> int | None:
        v = getattr(obj, attr, None)
        if v is None:
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def _opt_f100(obj: Any, attr: str) -> int | None:
        v = getattr(obj, attr, None)
        if v is None:
            return None
        try:
            fv = float(v)
            return int(round(fv * 100.0)) if math.isfinite(fv) else None
        except (TypeError, ValueError):
            return None

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with core_analyze.open_save_in_memory(path, reader) as save:
            cur_recs = list(save.player_season_stats())
            try:
                hist_recs = list(save.player_season_history())
            except (KeyError, AttributeError, NotImplementedError):
                hist_recs = []
                hist_supported = False
            except Exception as exc:
                # Treat fmsave ReaderCheckError / unsupported archive cleanly; never swallow MemoryError/OSError
                if exc.__class__.__name__ in ("ReaderCheckError", "UnsupportedSaveError", "UnsupportedBuildError"):
                    hist_recs = []
                    hist_supported = False
                else:
                    raise

            for h in hist_recs:
                uid = int(getattr(h, "player_uid", 0) or 0)
                if uid <= 0:
                    continue
                kind_val = str(getattr(h.kind, "value", h.kind)).lower()
                if kind_val not in comp_kinds:
                    continue
                mins = int(getattr(h, "minutes", 0) or 0)
                starts = int(getattr(h, "starts", 0) or 0)
                subs = int(getattr(h, "substitute_appearances", 0) or 0)
                if mins <= 0 and (starts + subs) <= 0:
                    continue
                yr = int(getattr(h, "season_year", 0) or 0)
                if yr <= 0:
                    continue
                club_uid = _opt_int(h, "club_uid")
                team_id = _opt_int(h, "team_id")
                comp_ref = _opt_int(h, "competition_reference")
                goals = int(getattr(h, "goals", 0) or 0)
                assists = int(getattr(h, "assists", 0) or 0)
                shots = int(getattr(h, "shots", 0) or 0)
                passes_att = int(getattr(h, "passes_attempted", 0) or 0)
                passes_comp = int(getattr(h, "passes_completed", 0) or 0)
                tackles_att = int(getattr(h, "tackles_attempted", 0) or 0)
                exact_sig = (
                    uid, yr, kind_val, club_uid, team_id, comp_ref,
                    starts, subs, mins, goals, assists, shots, passes_att, passes_comp, tackles_att,
                    _opt_f100(h, "average_rating"),
                    _opt_f100(h, "expected_goals"),
                    _opt_f100(h, "distance_km"),
                    int(getattr(h, "clean_sheets", 0) or 0),
                    int(getattr(h, "goals_allowed", 0) or 0),
                    _opt_int(h, "saves_held"),
                    int(getattr(h, "yellow_cards", 0) or 0),
                    int(getattr(h, "red_cards", 0) or 0),
                )
                if exact_sig in seen_archive_exact:
                    continue
                seen_archive_exact.add(exact_sig)

                by_year_uid.setdefault(yr, {}).setdefault(uid, []).append(h)
                all_by_uid.setdefault(uid, []).append(h)
                archived_rows_by_uid_yr.setdefault((uid, yr), []).append(h)
                if yr > player_max_yr.get(uid, 0):
                    player_max_yr[uid] = yr
                if yr > max_hist_yr:
                    max_hist_yr = yr

    if not _safe_source_key_matches(path, expected_source_key, reader):
        raise ValueError("The save changed while reading historical season statistics. Reload the save.")

    # Build tight dedup signatures ONLY from each player's latest archived year (prevents cross-season collisions!)
    hist_comp_sigs: dict[int, set[tuple[Any, ...]]] = {}
    hist_team_tot_sigs: dict[int, set[tuple[Any, ...]]] = {}
    for uid, latest_yr in player_max_yr.items():
        latest_rows = archived_rows_by_uid_yr.get((uid, latest_yr)) or ()
        u_csigs = hist_comp_sigs.setdefault(uid, set())
        by_team_tot: dict[tuple[int | None, int | None], list[int]] = {}
        for h in latest_rows:
            k_val = str(getattr(h.kind, "value", h.kind)).lower()
            t_id = _opt_int(h, "team_id")
            c_uid = _opt_int(h, "club_uid")
            st_i = int(getattr(h, "starts", 0) or 0)
            sb_i = int(getattr(h, "substitute_appearances", 0) or 0)
            mn_i = int(getattr(h, "minutes", 0) or 0)
            gl_i = int(getattr(h, "goals", 0) or 0)
            as_i = int(getattr(h, "assists", 0) or 0)
            sh_i = int(getattr(h, "shots", 0) or 0)
            pa_i = int(getattr(h, "passes_attempted", 0) or 0)
            pc_i = int(getattr(h, "passes_completed", 0) or 0)
            ta_i = int(getattr(h, "tackles_attempted", 0) or 0)
            fm_i = int(getattr(h, "fouls_made", 0) or 0)
            u_csigs.add((t_id, c_uid, k_val, st_i, sb_i, mn_i, gl_i, as_i, sh_i, pa_i, pc_i, ta_i, fm_i))
            # Also match by (club_uid, ...) when team_id is absent on either side
            if t_id is not None and c_uid is not None:
                u_csigs.add((None, c_uid, k_val, st_i, sb_i, mn_i, gl_i, as_i, sh_i, pa_i, pc_i, ta_i, fm_i))
            tot = by_team_tot.setdefault((t_id, c_uid), [0, 0, 0, 0, 0, 0, 0])
            tot[0] += st_i
            tot[1] += sb_i
            tot[2] += mn_i
            tot[3] += gl_i
            tot[4] += as_i
            tot[5] += sh_i
            tot[6] += pa_i
        u_tsigs = hist_team_tot_sigs.setdefault(uid, set())
        for (t_id, c_uid), vals in by_team_tot.items():
            u_tsigs.add((t_id, c_uid, *vals))
            if t_id is not None and c_uid is not None:
                u_tsigs.add((None, c_uid, *vals))
    archived_rows_by_uid_yr.clear()

    # Collect all UIDs that could have non-zero current-season base columns in FmStore (for zero-row padding)
    base_stat_uids: set[int] = set()
    # Group current-season records per player AND per (team_id, club_uid) so transfers & A+B teams stay exact
    cur_teams_by_uid: dict[int, dict[tuple[int | None, int | None], dict[str, list[Any]]]] = {}
    cur_cyo_by_uid: dict[int, list[Any]] = {}
    for st in cur_recs:
        uid = int(getattr(st, "player_uid", 0) or 0)
        if uid <= 0:
            continue
        if (
            int(getattr(st, "minutes", 0) or 0) > 0
            or int(getattr(st, "starts", 0) or 0) > 0
            or int(getattr(st, "substitute_appearances", 0) or 0) > 0
            or int(getattr(st, "goals", 0) or 0) > 0
            or int(getattr(st, "assists", 0) or 0) > 0
            or getattr(st, "average_rating", None) is not None
        ):
            base_stat_uids.add(uid)
        kind_val = str(getattr(st.kind, "value", st.kind)).lower()
        if kind_val == "calendar_year_overall":
            cur_cyo_by_uid.setdefault(uid, []).append(st)
        elif kind_val in ("overall", "league", "cup", "continental"):
            t_key = (_opt_int(st, "team_id"), _opt_int(st, "club_uid"))
            cur_teams_by_uid.setdefault(uid, {}).setdefault(t_key, {}).setdefault(kind_val, []).append(st)

    def _is_active_rec(rec: Any) -> bool:
        return (
            int(getattr(rec, "minutes", 0) or 0) > 0
            or (int(getattr(rec, "starts", 0) or 0) + int(getattr(rec, "substitute_appearances", 0) or 0)) > 0
        )

    all_cur_uids = set(cur_teams_by_uid.keys()) | set(cur_cyo_by_uid.keys())
    for uid in all_cur_uids:
        had_team_season_rows = False
        u_csigs = hist_comp_sigs.get(uid)
        u_tsigs = hist_team_tot_sigs.get(uid)
        for (t_id, c_uid), kinds in (cur_teams_by_uid.get(uid) or {}).items():
            comp_active = [
                r for r in ((kinds.get("league") or []) + (kinds.get("cup") or []) + (kinds.get("continental") or []))
                if _is_active_rec(r)
            ]
            if comp_active:
                had_team_season_rows = True
                for rec in comp_active:
                    k_val = str(getattr(rec.kind, "value", rec.kind)).lower()
                    rt_id = _opt_int(rec, "team_id")
                    rc_uid = _opt_int(rec, "club_uid")
                    stat_tail = (
                        k_val,
                        int(getattr(rec, "starts", 0) or 0),
                        int(getattr(rec, "substitute_appearances", 0) or 0),
                        int(getattr(rec, "minutes", 0) or 0),
                        int(getattr(rec, "goals", 0) or 0),
                        int(getattr(rec, "assists", 0) or 0),
                        int(getattr(rec, "shots", 0) or 0),
                        int(getattr(rec, "passes_attempted", 0) or 0),
                        int(getattr(rec, "passes_completed", 0) or 0),
                        int(getattr(rec, "tackles_attempted", 0) or 0),
                        int(getattr(rec, "fouls_made", 0) or 0),
                    )
                    if u_csigs and (
                        (rt_id, rc_uid, *stat_tail) in u_csigs
                        or (rc_uid is not None and (None, rc_uid, *stat_tail) in u_csigs)
                    ):
                        continue
                    all_by_uid.setdefault(uid, []).append(rec)
                continue

            ov_active = [r for r in (kinds.get("overall") or []) if _is_active_rec(r)]
            if ov_active:
                had_team_season_rows = True
                for rec in ov_active:
                    rt_id = _opt_int(rec, "team_id")
                    rc_uid = _opt_int(rec, "club_uid")
                    ov_tail = (
                        int(getattr(rec, "starts", 0) or 0),
                        int(getattr(rec, "substitute_appearances", 0) or 0),
                        int(getattr(rec, "minutes", 0) or 0),
                        int(getattr(rec, "goals", 0) or 0),
                        int(getattr(rec, "assists", 0) or 0),
                        int(getattr(rec, "shots", 0) or 0),
                        int(getattr(rec, "passes_attempted", 0) or 0),
                    )
                    if u_tsigs and (
                        (rt_id, rc_uid, *ov_tail) in u_tsigs
                        or (rc_uid is not None and (None, rc_uid, *ov_tail) in u_tsigs)
                    ):
                        continue
                    all_by_uid.setdefault(uid, []).append(rec)

        # Only include calendar_year_overall when player has no active current-season club rows AND
        # no archived season in the recent cycle (avoids double-counting Jan-May of just-completed season!)
        if not had_team_season_rows:
            p_max_y = player_max_yr.get(uid, 0)
            has_recent_archive = p_max_y > 0 and (max_hist_yr == 0 or p_max_y >= max_hist_yr - 1)
            if not has_recent_archive:
                cyo_active = [r for r in (cur_cyo_by_uid.get(uid) or ()) if _is_active_rec(r)]
                if cyo_active:
                    all_by_uid.setdefault(uid, []).extend(cyo_active)

    bundles_z: dict[str, tuple[bytes, bytes, int, int]] = {}
    u_cur, f_cur, r_cur = _extract_raw_stats_py(None, cur_recs)
    bundles_z["current"] = _compress_stats_bundle(
        u_cur, f_cur, r_cur, real_active_count=len(u_cur), zero_pad_uids=base_stat_uids,
    )

    u_all, f_all, r_all = _pack_raw_stats_records(all_by_uid)
    bundles_z["all"] = _compress_stats_bundle(
        u_all, f_all, r_all, real_active_count=len(u_all), zero_pad_uids=base_stat_uids,
    )

    years_meta: list[dict[str, Any]] = []
    for yr in sorted(by_year_uid.keys(), reverse=True):
        u_yr, f_yr, r_yr = _pack_raw_stats_records(by_year_uid[yr])
        if len(u_yr) <= 0:
            continue
        yk = f"year:{yr}"
        bundles_z[yk] = _compress_stats_bundle(
            u_yr, f_yr, r_yr, real_active_count=len(u_yr), zero_pad_uids=base_stat_uids,
        )
        years_meta.append({
            "key": yk,
            "year": int(yr),
            "label": f"Season {yr}",
            "player_count": int(len(u_yr)),
        })

    return {
        "bundles_z": bundles_z,
        "years": years_meta,
        "has_history": bool(years_meta),
        "history_supported": bool(hist_supported),
    }


def _fast_managed_db_id_hint(save: Any) -> tuple[int, str] | None:
    """Instant (~0.1 ms) FM27 structured-summary managed club lookup avoiding full save.managed_clubs() scan.

    Returns (db_id, club_short_name) only for unambiguous single-manager employed careers.
    """
    try:
        if str(getattr(save.info, "game", "")) != "FM27" or not hasattr(save, "_context"):
            return None
        from fmsave._layouts import SaveSummaryLayout, find_layout
        from fmsave._save import read_structured_summary
        from fmsave.readers._common import SAVE_SUMMARY_SECTION

        info = save.info
        with save._context.section(SAVE_SUMMARY_SECTION) as ss:
            sum_lay = find_layout(
                SaveSummaryLayout,
                SAVE_SUMMARY_SECTION,
                info.section_schemas.get(SAVE_SUMMARY_SECTION),
                info.build,
            ).layout
            structured = read_structured_summary(ss, sum_lay, info.build)
            if structured is not None and len(structured.profiles) == 1:
                _mgr, club_short, db_id = structured.profiles[0]
                db_id_i = int(db_id)
                short_s = str(club_short or "").strip()
                if db_id_i > 0 and short_s:
                    return (db_id_i, short_s)
    except Exception:
        return None
    return None


def _resolve_managed_club_from_hint(clubs: Sequence[Any], hint: tuple[int, str] | None) -> Any | None:
    """Safely match (db_id, short_name) hint against unique_id/uid + short_name/name; require unique match."""
    if hint is None:
        return None
    db_id, short_s = hint
    short_cf = short_s.casefold()
    matches = [
        c for c in clubs
        if (getattr(c, "unique_id", None) == db_id or int(getattr(c, "uid", -1)) == db_id)
        and (
            str(getattr(c, "short_name", "") or "").strip().casefold() == short_cf
            or str(getattr(c, "name", "") or "").strip().casefold() == short_cf
        )
    ]
    return matches[0] if len(matches) == 1 else None


def import_save_to_compact_store(
    p: Path,
    expected_key: str,
    include_stats: bool,
    config: dict[str, Any],
    reader: Any = core_analyze.fmsave,
    *,
    parser_mode: str | None = None,
) -> tuple[Any, Any, int, int | None, str, int | None, str]:
    """Import an FM save strictly in RAM into a transposed compressed FMCS09 CompactPlayerStore (zero disk writes).

    Fast path: single game_db Zstd loan, ~0.1 ms structured-summary managed club lookup,
    zero-tuple-roundtrip Rust decoder -> C-strided CompactPlayerStore builder, and single-read
    embedded 56-field rANS-compressed full season statistics block (~90-120 KB).
    """
    from compact_store import CompactPlayerStore, pack_season_full_layout_blob

    req_mode = str(parser_mode or config.get("save_parser_mode") or "rust").strip().lower()
    if req_mode not in ("rust", "python"):
        req_mode = "rust"

    used_parser = "python"
    store: Any = None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with core_analyze.open_save_in_memory(p, reader) as save:
            info = save.info
            can_try_rust = (
                req_mode == "rust"
                and hasattr(save, "_context")
                and hasattr(save, "_container_index")
            )

            # Instant (~0.1 ms) managed club hint from SAVE_SUMMARY_SECTION before touching game_db
            managed_hint = _fast_managed_db_id_hint(save)
            managed_uid: int | None = None
            club_name = ""
            nation_id: int | None = None

            if can_try_rust:
                try:
                    from fmsave._layouts import (
                        ContractLayout,
                        PersonBlockLayout,
                        PlayerRecordLayout,
                        SeasonStatsLayout,
                        find_layout,
                    )
                    from fmsave.models.contracts import SquadStatus
                    from fmsave.readers._common import GAME_DB_SECTION, SPAN_REGION
                    from rust_bridge import (
                        HAS_RUST_CORE,
                        check_save_parser_compatibility,
                        decode_save_players_rust,
                        decode_season_stats_rust_with_frame,
                        pack_save_layout_blob,
                    )

                    if not HAS_RUST_CORE:
                        raise RuntimeError("Rust core unavailable")
                    compat = check_save_parser_compatibility(core_analyze.fmsave, info)
                    if not compat.get("compatible"):
                        raise RuntimeError(compat.get("detail") or "Rust save decoder incompatible")

                    schema = info.section_schemas.get(GAME_DB_SECTION)
                    build = info.build
                    p_lay = find_layout(PlayerRecordLayout, GAME_DB_SECTION, schema, build).layout
                    per_lay = find_layout(PersonBlockLayout, GAME_DB_SECTION, schema, build).layout
                    c_lay = find_layout(ContractLayout, GAME_DB_SECTION, schema, build).layout
                    s_lay = find_layout(SeasonStatsLayout, SPAN_REGION, None, build).layout
                    layout_blob = pack_save_layout_blob(p_lay, per_lay, c_lay)

                    # Read season stats frame ONCE (reused for both basic cols & full 56-field FMCS09 block!)
                    stats_by_pindex: dict[int, tuple[int, int, int, int, float | None]] = {}
                    season_body: bytes | None = None
                    if include_stats:
                        stats_by_pindex, season_body = decode_season_stats_rust_with_frame(save, s_lay)

                    # Hold ONE game_db loan across clubs + club_index + name_pools + decode_save_players_rust + club colors!
                    ctx = save._context
                    club_colors_blob = b""
                    with ctx.section(GAME_DB_SECTION) as game_db:
                        clubs = list(save.clubs())
                        club_genders = {
                            int(c.uid): g for c in clubs if (g := _club_gender_value(c)) is not None
                        }
                        club = _resolve_managed_club_from_hint(clubs, managed_hint)
                        if club is not None:
                            managed_uid = int(club.uid)
                            club_name = club.name or ""
                            nation_id = getattr(club, "nation_id", None)
                        if managed_uid is None:
                            managed = save.managed_clubs()
                            managed_uid = managed[0].club_uid if managed else None
                            club = next((c for c in clubs if c.uid == managed_uid), None)
                            club_name = club.name if club is not None else ""
                            nation_id = getattr(club, "nation_id", None)

                        club_idx = ctx.club_index()
                        name_pools = ctx.name_pools()
                        rows_b, var_b, attr_b, pos_b, _dev_b, _age_b, _dense_b, count = decode_save_players_rust(
                            game_db, name_pools, layout_blob, info.game_date, club_idx
                        )
                        try:
                            from compact_store import pack_club_colors_blob, scan_club_colors_rust

                            n_ctbl = int(getattr(club_idx, "table_row_count", 0) or 0)
                            if n_ctbl > 0:
                                cc_arr = scan_club_colors_rust(game_db, n_ctbl)
                                club_colors_blob = pack_club_colors_blob(cc_arr, club_idx.uid_by_club_index)
                        except Exception:
                            club_colors_blob = b""

                    squad_labels = {
                        int(m.value): m.name.replace("_", " ").title()
                        for m in SquadStatus
                        if int(m.value) >= 0
                    }
                    meta = {
                        "source_key": expected_key,
                        "save_path": str(p),
                        "save_name": p.name,
                        "game": str(info.game),
                        "build": str(info.build),
                        "game_date": str(info.game_date),
                        "managed_club_uid": "" if managed_uid is None else str(managed_uid),
                        "managed_club_name": club_name,
                        "managed_club_nation_id": "" if nation_id is None else str(nation_id),
                        "player_count": str(count),
                        "stats_ready": "1" if include_stats else "0",
                        "full_stats_ready": "0",
                        "parser_used": "rust",
                    }
                    store, pidx_arr, uid_arr = CompactPlayerStore.from_rust_decode(
                        rows_b, var_b, attr_b, pos_b, count,
                        clubs, club_genders, stats_by_pindex, squad_labels, meta,
                    )
                    del rows_b, var_b, attr_b, pos_b, stats_by_pindex
                    if club_colors_blob:
                        try:
                            store.set_club_colors_blob(club_colors_blob)
                        except Exception:
                            pass
                        del club_colors_blob
                    if include_stats:
                        attached_full = False
                        if season_body:
                            try:
                                full_lay_blob = pack_season_full_layout_blob(s_lay)
                                attached_full = store.attach_stats_frame(season_body, full_lay_blob, pidx_arr, uid_arr) >= 0
                            except Exception:
                                attached_full = False
                        else:
                            attached_full = True
                        store.meta["full_stats_ready"] = "1" if attached_full else "0"
                    del season_body, pidx_arr, uid_arr
                    used_parser = "rust"
                except Exception:
                    if store is not None:
                        store.close()
                    store = None
                    can_try_rust = False

            if store is None:
                clubs = list(save.clubs())
                club_genders = {
                    int(c.uid): g for c in clubs if (g := _club_gender_value(c)) is not None
                }
                club = _resolve_managed_club_from_hint(clubs, managed_hint)
                if club is not None:
                    managed_uid = int(club.uid)
                    club_name = club.name or ""
                    nation_id = getattr(club, "nation_id", None)
                if managed_uid is None:
                    managed = save.managed_clubs()
                    managed_uid = managed[0].club_uid if managed else None
                    club = next((c for c in clubs if c.uid == managed_uid), None)
                    club_name = club.name if club is not None else ""
                    nation_id = getattr(club, "nation_id", None)

                players = save.players()
                count = len(players)
                season_recs = list(save.player_season_stats()) if include_stats else None
                stats_map = _season_stats_py(save, season_recs) if include_stats else {}
                base_rows = _player_db_rows_py(players, stats_map, club_genders)
                rows_iter = base_rows
                used_parser = "python"

                meta = {
                    "source_key": expected_key,
                    "save_path": str(p),
                    "save_name": p.name,
                    "game": str(info.game),
                    "build": str(info.build),
                    "game_date": str(info.game_date),
                    "managed_club_uid": "" if managed_uid is None else str(managed_uid),
                    "managed_club_name": club_name,
                    "managed_club_nation_id": "" if nation_id is None else str(nation_id),
                    "player_count": str(count),
                    "stats_ready": "1" if include_stats else "0",
                    "full_stats_ready": "0",
                    "parser_used": used_parser,
                }
                store = CompactPlayerStore.from_rows(rows_iter, meta)
                try:
                    from compact_store import pack_club_colors_blob, scan_club_colors_rust

                    ctx_py = getattr(save, "_context", None)
                    if ctx_py is not None:
                        game_db_py = ctx_py.game_db()
                        club_idx_py = ctx_py.club_index()
                        n_ctbl_py = int(getattr(club_idx_py, "table_row_count", 0) or 0)
                        if n_ctbl_py > 0 and game_db_py:
                            cc_arr_py = scan_club_colors_rust(game_db_py, n_ctbl_py)
                            cc_blob_py = pack_club_colors_blob(cc_arr_py, club_idx_py.uid_by_club_index)
                            if cc_blob_py:
                                store.set_club_colors_blob(cc_blob_py)
                except Exception:
                    pass
                if include_stats:
                    attached_full = False
                    try:
                        u_arr, f_arr, r_sc = _extract_raw_stats_py(save, season_recs)
                        if len(u_arr) > 0:
                            attached_full = store.attach_stats_raw(u_arr, f_arr, r_sc) >= 0
                        else:
                            attached_full = True
                    except Exception:
                        attached_full = False
                    store.meta["full_stats_ready"] = "1" if attached_full else "0"

    if source_key(p, reader) != expected_key:
        if store is not None:
            store.close()
        raise OSError(f"Save changed during import: {p}")
    return store, info, count, managed_uid, club_name, nation_id, used_parser


def fetch_season_stats_map(
    path: Path,
    expected_source_key: str,
    *,
    parser_mode: str = "rust",
    reader: Any = core_analyze.fmsave,
) -> dict[int, tuple[int, int, int, int, float | None]]:
    """Read per-player season stats from a save strictly in memory (zero disk writes)."""
    if not path.is_file() or source_key(path, reader) != expected_source_key:
        raise ValueError("Reload the save to read season statistics for this version.")
    out: dict[int, tuple[int, int, int, int, float | None]] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with core_analyze.open_save_in_memory(path, reader) as save:
            used_rust = False
            if str(parser_mode).lower() == "rust" and hasattr(save, "_context") and hasattr(save, "_container_index"):
                try:
                    from fmsave._layouts import SeasonStatsLayout, find_layout
                    from fmsave.readers._common import SPAN_REGION
                    from rust_bridge import HAS_RUST_CORE, decode_season_stats_rust

                    if HAS_RUST_CORE:
                        s_lay = find_layout(SeasonStatsLayout, SPAN_REGION, None, save.info.build).layout
                        p_stats = decode_season_stats_rust(save, s_lay)
                        records = save._context.player_records()
                        uids = records.uids
                        pidxs = records.pindexes
                        amb = records.ambiguous_positions
                        for pos, pidx in enumerate(pidxs):
                            if pos in amb:
                                continue
                            st = p_stats.get(int(pidx))
                            if st is not None:
                                caps, apps, goals, assists, avg_r = st
                                out[int(uids[pos])] = (
                                    int(caps),
                                    int(apps),
                                    int(goals),
                                    int(assists),
                                    round(float(avg_r), 2) if avg_r is not None else None,
                                )
                        used_rust = True
                except Exception:
                    used_rust = False
            if not used_rust:
                stats = _season_stats_py(save)
                for uid, v in stats.items():
                    out[int(uid)] = (
                        int(v["caps"]),
                        int(v["apps"]),
                        int(v["goals"]),
                        int(v["assists"]),
                        round(float(v["avg_rating"]), 2) if v["avg_rating"] is not None else None,
                    )
    if source_key(path, reader) != expected_source_key:
        raise ValueError("The save changed while reading season statistics. Reload the save.")
    return out


def attach_full_season_stats_to_store(
    store: Any,
    path: Path,
    expected_source_key: str,
    *,
    parser_mode: str = "rust",
    reader: Any = core_analyze.fmsave,
) -> bool:
    """Upgrade a lazy-loaded (stats_ready=='0') CompactPlayerStore with both basic + full 56-field stats in RAM."""
    if not path.is_file() or source_key(path, reader) != expected_source_key:
        raise ValueError("Reload the save to read season statistics for this version.")
    from compact_store import pack_season_full_layout_blob

    basic_out: dict[int, tuple[int, int, int, int, float | None]] = {}
    rust_frame_payload: tuple[bytes, bytes, array, array] | None = None
    py_raw_payload: tuple[array, array, int] | None = None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with core_analyze.open_save_in_memory(path, reader) as save:
            used_rust = False
            if str(parser_mode).lower() == "rust" and hasattr(save, "_context") and hasattr(save, "_container_index"):
                try:
                    from fmsave._layouts import SeasonStatsLayout, find_layout
                    from fmsave.readers._common import SPAN_REGION
                    from rust_bridge import HAS_RUST_CORE, decode_season_stats_rust_with_frame

                    if HAS_RUST_CORE:
                        s_lay = find_layout(SeasonStatsLayout, SPAN_REGION, None, save.info.build).layout
                        p_stats, season_body = decode_season_stats_rust_with_frame(save, s_lay)
                        records = save._context.player_records()
                        uids = records.uids
                        pidxs = records.pindexes
                        amb = records.ambiguous_positions
                        pidx_arr = array("I")
                        suid_arr = array("q")
                        for pos, pidx in enumerate(pidxs):
                            if pos in amb:
                                continue
                            pi = int(pidx)
                            su = int(uids[pos])
                            pidx_arr.append(pi & 0xFFFFFFFF)
                            suid_arr.append(su)
                            st = p_stats.get(pi)
                            if st is not None:
                                caps, apps, goals, assists, avg_r = st
                                basic_out[su] = (
                                    int(caps),
                                    int(apps),
                                    int(goals),
                                    int(assists),
                                    round(float(avg_r), 2) if avg_r is not None else None,
                                )
                        if season_body and len(pidx_arr) > 0:
                            full_lay_blob = pack_season_full_layout_blob(s_lay)
                            rust_frame_payload = (season_body, full_lay_blob, pidx_arr, suid_arr)
                        used_rust = True
                except Exception:
                    used_rust = False
                    rust_frame_payload = None
                    basic_out.clear()
            if not used_rust or rust_frame_payload is None:
                py_recs = list(save.player_season_stats())
                if not basic_out:
                    stats = _season_stats_py(save, py_recs)
                    for uid, v in stats.items():
                        basic_out[int(uid)] = (
                            int(v["caps"]),
                            int(v["apps"]),
                            int(v["goals"]),
                            int(v["assists"]),
                            round(float(v["avg_rating"]), 2) if v["avg_rating"] is not None else None,
                        )
                if rust_frame_payload is None:
                    u_arr, f_arr, r_sc = _extract_raw_stats_py(save, py_recs)
                    if len(u_arr) > 0:
                        py_raw_payload = (u_arr, f_arr, r_sc)
    if not _safe_source_key_matches(path, expected_source_key, reader):
        raise ValueError("The save changed while reading season statistics. Reload the save.")
    attached = False
    if rust_frame_payload is not None:
        sb_body, lay_blob, pidx_arr, suid_arr = rust_frame_payload
        attached = store.attach_stats_frame(sb_body, lay_blob, pidx_arr, suid_arr) >= 0
    if not attached and py_raw_payload is not None:
        u_arr, f_arr, r_sc = py_raw_payload
        attached = store.attach_stats_raw(u_arr, f_arr, r_sc) >= 0
    has_no_stats = (rust_frame_payload is None and py_raw_payload is None)
    if not attached and has_no_stats:
        # Clear any stale attached season stats on empty-season saves
        attached = store.attach_stats_raw(array("q"), array("H"), 10) >= 0
    store.update_season_stats(basic_out)
    store.meta["full_stats_ready"] = "1" if (attached or has_no_stats) else "0"
    return bool(attached or has_no_stats)


def ensure_season_stats_db(conn: sqlite3.Connection, meta: dict[str, str], parser_mode: str = "rust") -> None:
    if meta.get("stats_ready") != "0":
        return
    path = Path(meta["save_path"])
    if not path.is_file() or source_key(path) != meta["source_key"]:
        raise ValueError("Reload the save to read season statistics for this version.")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with core_analyze.open_save_in_memory(path, core_analyze.fmsave) as save:
            used_rust = False
            if str(parser_mode).lower() == "rust" and hasattr(save, "_context") and hasattr(save, "_container_index"):
                try:
                    from fmsave._layouts import SeasonStatsLayout, find_layout
                    from fmsave.readers._common import SPAN_REGION
                    from rust_bridge import HAS_RUST_CORE, decode_season_stats_rust

                    if HAS_RUST_CORE:
                        s_lay = find_layout(SeasonStatsLayout, SPAN_REGION, None, save.info.build).layout
                        p_stats = decode_season_stats_rust(save, s_lay)
                        records = save._context.player_records()
                        uids = records.uids
                        pidxs = records.pindexes
                        amb = records.ambiguous_positions
                        updates = []
                        empty = (0, 0, 0, 0, None)
                        for pos, pidx in enumerate(pidxs):
                            if pos in amb:
                                continue
                            st = p_stats.get(int(pidx))
                            if st is not None:
                                caps, apps, goals, assists, avg_r = st
                                updates.append((caps, apps, goals, assists, avg_r, int(uids[pos])))
                        if updates:
                            conn.executemany(
                                "UPDATE players SET caps=?, apps=?, goals=?, assists=?, avg_rating=? WHERE save_uid=?",
                                updates,
                            )
                        used_rust = True
                except Exception:
                    used_rust = False
            if not used_rust:
                stats = _season_stats_py(save)
                conn.executemany(
                    "UPDATE players SET caps=?, apps=?, goals=?, assists=?, avg_rating=? WHERE save_uid=?",
                    (
                        (v["caps"], v["apps"], v["goals"], v["assists"],
                         round(v["avg_rating"], 2) if v["avg_rating"] is not None else None, uid)
                        for uid, v in stats.items()
                    ),
                )
    if source_key(path) != meta["source_key"]:
        raise ValueError("The save changed while reading season statistics. Reload the save.")
    conn.execute("UPDATE meta SET value='1' WHERE key='stats_ready'")


# Verified FM27 editor database IDs -> official league names (both loaded & unloaded domestic leagues)
COMPETITION_DB_NAMES: dict[int, str] = {
    # England
    11: "Premier League",
    12: "EFL Championship",
    13: "EFL League One",
    14: "EFL League Two",
    109201: "National League",
    5123055: "National League South",
    # Spain
    67: "La Liga",
    68: "La Liga 2",
    2000048844: "Primera Federación Gr. 1",
    2000048846: "Primera Federación Gr. 2",
    2000099903: "Segunda Federación Gr. 1",
    2000099906: "Segunda Federación Gr. 4",
    # Italy
    32: "Serie A",
    33: "Serie B",
    43127172: "Serie C Girone A",
    43127173: "Serie C Girone B",
    43127174: "Serie C Girone C",
    # Germany
    22: "Bundesliga",
    23: "2. Bundesliga",
    35010926: "3. Liga",
    27: "Regionalliga Südwest",
    91107111: "Regionalliga Bayern",
    91107110: "Regionalliga Nordost",
    # France
    16: "Ligue 1",
    17: "Ligue 2",
    18: "Championnat National",
    19: "National 2 Gr. A",
    914522: "National 2 Gr. B",
    914523: "National 2 Gr. C",
    # Portugal
    60: "Liga Portugal",
    61: "Liga Portugal 2",
    2000112233: "Liga 3",
    # Netherlands
    29: "Eredivisie",
    30: "Eerste Divisie",
    37059991: "Tweede Divisie",
    # Belgium
    1: "Belgian Pro League",
    2: "Challenger Pro League",
    2000370106: "Belgian National Division 1",
    # Turkey
    130286: "Süper Lig",
    463479: "TFF 1. Lig",
    463485: "TFF 2. Lig (Beyaz)",
    463486: "TFF 2. Lig (Kırmızı)",
    # Scotland
    45: "Scottish Premiership",
    46: "Scottish Championship",
    47: "Scottish League One",
    48: "Scottish League Two",
    # Austria, Switzerland, Greece, Denmark, Norway, Sweden
    136543: "Austrian Bundesliga",
    136544: "Austrian 2. Liga",
    137889: "Swiss Super League",
    137890: "Swiss Challenge League",
    129650: "Super League Greece",
    129651: "Super League Greece 2",
    6: "Danish Superliga",
    7: "Danish 1. Division",
    1300397: "Eliteserien",
    1300398: "OBOS-ligaen",
    50: "Allsvenskan",
    52: "Superettan",
    # Central, Eastern & Northern Europe
    131287: "Czech First League",
    131288: "Czech National League",
    129645: "Croatian HNL",
    129646: "Prva NL (Croatia)",
    129558: "Ekstraklasa",
    129559: "I Liga (Poland)",
    130486: "Russian Premier League",
    130487: "Russian First League",
    5314301: "Ukrainian Premier League",
    5314302: "Ukrainian First League",
    132321: "Serbian SuperLiga",
    5776050: "Serbian First League",
    7540024: "Romanian SuperLiga",
    150913: "Liga II (Romania)",
    7520391: "Nemzeti Bajnokság I",
    692430: "Cypriot First Division",
    7860000: "Israeli Premier League",
    7500000: "Bulgarian First League",
    7560276: "Slovak First League",
    7580000: "Slovenian PrvaLiga",
    129120: "Veikkausliiga",
    7840132: "Besta deild karla",
    8401073: "Premier League of Bosnia",
    59006943: "Azerbaijan Premier League",
    59126495: "Erovnuli Liga",
    59006196: "Armenian Premier League",
    129372: "League of Ireland Premier Division",
    129373: "League of Ireland First Division",
    130672: "Cymru Premier",
    # South America
    102423: "Brasileirão Série A",
    107191: "Brasileirão Série B",
    107192: "Brasileirão Série C",
    19127222: "Brasileirão Série D",
    102421: "Liga Profesional Argentina",
    102422: "Primera Nacional (Argentina)",
    5260948: "Categoría Primera A",
    5260950: "Categoría Primera B",
    5250792: "Campeonato Nacional (Chile)",
    5250793: "Primera B (Chile)",
    5512770: "Primera División (Uruguay)",
    5512771: "Segunda División (Uruguay)",
    80000566: "LigaPro (Ecuador)",
    5290551: "Liga 1 (Peru)",
    79010950: "Primera División (Paraguay)",
    86000001: "Liga FUTVE",
    # North & Central America
    135973: "Liga MX",
    2000017067: "Liga de Expansión MX",
    40: "MLS",
    2000132563: "NWSL",
    20033731: "USL Championship West",
    20033732: "USL Championship East",
    20502998: "Canadian Premier League",
    # Asia & Oceania
    7920263: "Saudi Pro League",
    102428: "J1 League",
    115424: "J2 League",
    791180: "J3 League",
    136407: "K League 1",
    66029602: "K League 2",
    66010517: "K3 League",
    129985: "A-League Men",
    2000129935: "A-League Women",
    7880000: "UAE Pro League",
    5632126: "Qatar Stars League",
    130931: "Chinese Super League",
    1018789: "Persian Gulf Pro League",
    59135038: "Uzbekistan Super League",
    59007527: "Kazakhstan Premier League",
    # Africa
    12015393: "Egyptian Premier League",
    131234: "South African Premiership",
    131235: "Motsepe Foundation Championship",
    12019395: "Botola Pro",
    12019164: "Tunisian Ligue 1",
}

_CONTINENTAL_COMP_DB_IDS: frozenset[int] = frozenset({
    1301394,     # UEFA Champions League
    1301396,     # UEFA Europa League
    31051584,    # UEFA Conference League
    104552,      # UEFA Super Cup
    214404,      # UEFA Youth League
    2000179924,  # UEFA Women's Champions League
    102415,      # Copa Libertadores
    102419,      # Copa Sudamericana
    127286,      # AFC Champions League Elite
    127299,      # CAF Champions League
    100025,      # CONCACAF Champions Cup
    104555,      # FIFA Club World Cup
})

_CLUB_META_REC_STRUCT = struct.Struct("<qiibhhhqqqBBhBiBBII")
_CLUB_COLOR_NONE = 0xFF000000
_LIVE_PTS_NONE = -32768  # i16::MIN sentinel so valid negative points deductions (-1, -5, -10) display cleanly!
_CLUBS_META_V2_MAGIC = b"FMCX"


def pack_clubs_meta_v2_wire(meta_blob: bytes, extras_by_uid: dict[int, dict[str, Any]]) -> bytes:
    """Pack Rust ClubMetaBlock + zlib-compressed per-club extras sidecar into a single pipe payload."""
    extras_raw = (
        json.dumps(
            {str(k): v for k, v in extras_by_uid.items() if v},
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        if extras_by_uid
        else b"{}"
    )
    extras_z = zlib.compress(extras_raw, level=1)
    return _CLUBS_META_V2_MAGIC + struct.pack("<II", len(meta_blob), len(extras_z)) + meta_blob + extras_z


def unpack_clubs_meta_v2_wire(payload: bytes) -> tuple[bytes, dict[int, dict[str, Any]]]:
    """Unpack a v2 wire envelope (or gracefully accept a raw v1 ClubMetaBlock; reject truncated/corrupt FMCX)."""
    if not payload:
        return b"", {}
    if payload[:4] == _CLUBS_META_V2_MAGIC:
        if len(payload) < 12:
            return b"", {}
        m_len, e_len = struct.unpack_from("<II", payload, 4)
        off = 12
        if off + m_len + e_len != len(payload):
            return b"", {}
        meta_blob = payload[off : off + m_len]
        extras_z = payload[off + m_len : off + m_len + e_len]
        extras_out: dict[int, dict[str, Any]] = {}
        if e_len > 0:
            try:
                raw = json.loads(zlib.decompress(extras_z).decode("utf-8", errors="replace"))
                if not isinstance(raw, dict):
                    return b"", {}
                for k, v in raw.items():
                    if isinstance(v, dict):
                        try:
                            extras_out[int(k)] = v
                        except (TypeError, ValueError):
                            pass
            except Exception:
                return b"", {}
        return meta_blob, extras_out
    return payload, {}


def _scan_team_divisions_and_stadiums(
    game_db: bytes,
    team_to_club: dict[int, tuple[int, int]],
    uid_by_club_index: dict[int, int],
    comp_db_by_cid: dict[int, int],
    stad_uid_by_ord: dict[int, int],
    st_lay: Any,
) -> tuple[dict[int, int], dict[int, int], set[int]]:
    """Walk FM27's Team (ClubStatus) table once by senior slot-0 team_id to extract each club's
    exact current domestic division (+13) and direct home stadium UID (+25)."""
    if not game_db or not team_to_club or st_lay is None:
        return {}, {}, set()
    buf_len = len(game_db)
    find_b = game_db.find
    pack_u32 = struct.Struct("<I").pack
    pack_u32p = struct.Struct("<II").pack
    u32 = struct.Struct("<I").unpack_from
    u32p = struct.Struct("<II").unpack_from
    ord_off = int(st_lay.ordinal_offset)
    ord_lim = int(st_lay.ordinal_limit)
    k_off = int(st_lay.kind_offset)
    n_kind = int(st_lay.normal_kind)
    acc_kinds = (n_kind, int(st_lay.stub_kind))
    win = max(int(st_lay.search_window_bytes) * 2, 262144)
    max_lead_misses = int(st_lay.maximum_leading_misses)
    div_off_rel = int(st_lay.reputation_offset) + 2   # +13 in FM27 Team/ClubStatus normal record
    stad_off_rel = int(st_lay.reputation_offset) + 14  # +25 in FM27 Team/ClubStatus normal record

    # 1. Anchor start of the Team table using the first valid (cuid-1, cuid-1) hit
    table_start = 0
    found_anchor = False
    lead_misses = 0
    for c_i, cuid_raw in sorted(uid_by_club_index.items()):
        if int(c_i) == 0:
            continue
        cuid = int(cuid_raw)
        if cuid <= 0 or cuid > 0xFFFFFFFF:
            continue
        su = cuid - 1
        pair = pack_u32p(su, su)
        hit = find_b(pair, 0, buf_len)
        while hit >= 0:
            oa = hit + ord_off
            ka = hit + k_off
            if 0 <= oa and oa + 4 <= buf_len and 0 <= ka < buf_len:
                ov = u32(game_db, oa)[0]
                kv = game_db[ka]
                if ov < ord_lim and kv in acc_kinds:
                    table_start = max(0, oa - max(65536, int(ov) * 512))
                    found_anchor = True
                    break
            hit = find_b(pair, hit + 1, buf_len)
        if found_anchor:
            break
        lead_misses += 1
        if lead_misses >= max_lead_misses:
            return {}, {}, set()
    if not found_anchor:
        return {}, {}, set()

    # 2. Walk every club's senior team (slot == 0) in ascending team_id order (eliminates reserve-team bleed)
    senior_teams = sorted(
        (int(tid), int(cuid))
        for tid, (cuid, slot) in team_to_club.items()
        if int(slot) == 0 and 1 <= int(tid) <= ord_lim
    )
    div_by_club: dict[int, int] = {}
    stad_by_club: dict[int, int] = {}
    stad_zero_clubs: set[int] = set()
    cur = table_start
    consec_miss = 0
    for tid, cuid in senior_teams:
        needle = pack_u32(tid - 1)
        search_win = (win * 8) if consec_miss >= 8 else win
        end = min(buf_len, cur + search_win)
        oa = find_b(needle, cur, end)
        matched = False
        while oa >= 0:
            hit = oa - ord_off
            ka = hit + k_off
            if 0 <= hit and hit + 8 <= buf_len and 0 <= ka < buf_len:
                u1, u2 = u32p(game_db, hit)
                kv = game_db[ka]
                if u1 == u2 and u1 not in (0, 0xFFFFFFFF) and kv in acc_kinds:
                    cur = ka
                    consec_miss = 0
                    matched = True
                    if kv == n_kind:
                        if comp_db_by_cid and hit + div_off_rel + 4 <= buf_len:
                            dc = int(u32(game_db, hit + div_off_rel)[0])
                            db_id = comp_db_by_cid.get(dc)
                            if db_id is not None and db_id not in _CONTINENTAL_COMP_DB_IDS:
                                div_by_club[cuid] = dc
                        if hit + stad_off_rel + 4 <= buf_len:
                            sv = int(u32(game_db, hit + stad_off_rel)[0])
                            if sv != 0xFFFFFFFF:
                                if sv == 0:
                                    stad_zero_clubs.add(cuid)
                                elif stad_uid_by_ord:
                                    suid = stad_uid_by_ord.get(sv - 1)
                                    if suid is not None:
                                        stad_by_club[cuid] = int(suid)
                    break
            oa = find_b(needle, oa + 1, end)
        if not matched:
            consec_miss += 1
    return div_by_club, stad_by_club, stad_zero_clubs


def _pack_mgr_scan_layout_blob(
    staff_lay: Any,
    contract_lay: Any,
    person_lay: Any,
    team_lay: Any,
    clock_year: int,
    target_job: int = 16,
) -> bytes | None:
    if staff_lay.job_offset is None:
        return None
    tag = bytes(contract_lay.tag)
    offer_off = -1 if staff_lay.offer_marker_offset is None else int(staff_lay.offer_marker_offset)
    pers_lo, pers_hi = person_lay.personality_range
    return (
        struct.pack("<B", len(tag))
        + tag
        + struct.pack(
            "<iiiiiiiiBBIHHHHHHBIIIHBBBHBHHhHHIIIH",
            int(contract_lay.selector_offset),
            int(contract_lay.team_id_offset),
            int(contract_lay.wage_offset),
            int(staff_lay.job_offset),
            offer_off,
            int(staff_lay.uid_offset),
            int(staff_lay.uid_copy_offset),
            int(staff_lay.kind_offset),
            int(staff_lay.staff_kind) & 0xFF,
            int(target_job) & 0xFF,
            int(staff_lay.allocated_uid_minimum),
            int(staff_lay.entry_count_offset),
            int(staff_lay.entry_bytes),
            int(staff_lay.ability_base_offset),
            int(staff_lay.current_ability_offset),
            int(staff_lay.potential_ability_offset),
            int(staff_lay.sentinel_offset),
            int(staff_lay.sentinel_value) & 0xFF,
            int(staff_lay.contract_header_search_bytes),
            int(staff_lay.person_block_offset_after_tag),
            int(staff_lay.person_block_search_bytes),
            int(person_lay.personality_offset_from_birth),
            int(person_lay.personality_count) & 0xFF,
            int(pers_lo) & 0xFF,
            int(pers_hi) & 0xFF,
            int(person_lay.date_zero_bytes_offset_from_birth),
            int(person_lay.date_zero_bytes_count) & 0xFF,
            int(person_lay.nation_id_offset_from_birth),
            int(person_lay.legal_name_offset_from_block_start),
            int(person_lay.trait_bits_offset_from_block_start),
            int(person_lay.legal_name_length_min),
            int(person_lay.legal_name_length_max),
            int(person_lay.name_id_limit),
            int(staff_lay.discovery_selector_maximum),
            int(team_lay.team_id_range[1]),
            int(clock_year),
        )
    )


def build_fallback_clubs_meta_blob(managed_club_uid: int | None) -> bytes:
    """Minimal fallback ClubMetaBlock for exported .db saves (preserves ★ managed club badge without .fm file)."""
    if managed_club_uid is None:
        return struct.pack("<I", 0)
    i64_min = -(1 << 63)
    pack_rec = _CLUB_META_REC_STRUCT.pack
    empty_s = b"\x00\x00"
    return (
        struct.pack("<I", 1)
        + pack_rec(
            int(managed_club_uid), -1, -1, -1, -1, -1, _LIVE_PTS_NONE,
            i64_min, i64_min, i64_min, 0, 0, -1, 255, -1, 1, 0,
            _CLUB_COLOR_NONE, _CLUB_COLOR_NONE,
        )
        + empty_s * 6
    )


def build_clubs_meta_and_extras(
    path: Path | None,
    expected_source_key: str,
    *,
    managed_club_uid: int | None = None,
    reader: Any = core_analyze.fmsave,
) -> tuple[bytes, dict[int, dict[str, Any]]]:
    """Extract rich club metadata (clubs, Rust-scanned senior head managers, nations, ALL loaded &
    unloaded domestic leagues, finances, facilities, stadiums & affiliates) in ONE game_db pass."""
    from compact_store import scan_club_colors_rust, scan_club_managers_rust

    if path is None or not path.is_file() or path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
        return b"", {}
    if expected_source_key and source_key(path, reader) != expected_source_key:
        return b"", {}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with core_analyze.open_save_in_memory(path, reader) as save:
            info = save.info
            game_date = getattr(info, "game_date", None)
            clock_year = int(getattr(game_date, "year", 2026) or 2026)
            game_month = int(getattr(game_date, "month", 12) or 12)
            game_day = int(getattr(game_date, "day", 31) or 31)
            ctx = getattr(save, "_context", None)

            human_mgr_by_club: dict[int, str] = {}
            managers_by_club: dict[int, tuple[str, int, int, int]] = {}  # club_uid -> (name, ca, age, nation_id)
            clubs_list: list[Any] = []
            comp_db_by_cid: dict[int, int] = {}
            fin_by_club: dict[int, tuple[int, int, int]] = {}
            fac_by_club: dict[int, tuple[int, int]] = {}
            league_by_club: dict[int, tuple[str, int, int]] = {}
            loaded_league_clubs: set[int] = set()
            colors_by_club: dict[int, tuple[int, int]] = {}
            extras_by_club: dict[int, dict[str, Any]] = {}

            try:
                from qt_ui.columns import nation_display_name as _nat_disp_fn
            except Exception:
                _nat_disp_fn = None

            def _resolve_nat_name(nid: int) -> tuple[str, str]:
                nkey = core_analyze.nation_svg_key(nid)
                nname = _nat_disp_fn(nkey) if (_nat_disp_fn is not None and nkey and nkey != "XX") else ""
                if not nname or nname == nkey:
                    nname = core_analyze.nation_label(nid) or nkey or ""
                return nname, nkey

            def _extract_all(game_db: bytes | None) -> None:
                nonlocal clubs_list, comp_db_by_cid
                status_div_by_club: dict[int, int] = {}
                team_stad_by_club: dict[int, int] = {}
                team_stad_zero_clubs: set[int] = set()
                training_stad_by_club: dict[int, int] = {}
                stad_uid_by_ord: dict[int, int] = {}
                # 1. Human managed clubs
                try:
                    for mc in save.managed_clubs():
                        if mc.club_uid is not None:
                            human_mgr_by_club[int(mc.club_uid)] = str(getattr(mc, "manager_name", "") or "").strip()
                except Exception:
                    pass

                # 2. Club index, competition_index, Team divisions/stadiums & Rust parallel head-manager scan
                # Keep each fmsave internal import isolated so a future rename never cascade-breaks sibling extractors.
                used_ctx_clubs = False
                club_idx = None
                if ctx is not None and game_db is not None:
                    try:
                        club_idx = ctx.club_index()
                        clubs_list = list(club_idx.clubs)
                        used_ctx_clubs = True
                    except Exception:
                        club_idx = None
                        used_ctx_clubs = False
                if club_idx is not None and game_db is not None:
                    try:
                        n_ctbl = int(getattr(club_idx, "table_row_count", 0) or 0)
                        if n_ctbl > 0:
                            cc_arr = scan_club_colors_rust(game_db, n_ctbl)
                            n_pairs = len(cc_arr) // 2
                            for cidx_k, cuid_v in club_idx.uid_by_club_index.items():
                                idx_i = int(cidx_k)
                                if 0 <= idx_i < n_pairs:
                                    bg_c = int(cc_arr[idx_i * 2])
                                    fg_c = int(cc_arr[idx_i * 2 + 1])
                                    if bg_c != _CLUB_COLOR_NONE:
                                        colors_by_club[int(cuid_v)] = (bg_c, fg_c)
                    except Exception:
                        pass
                    try:
                        cidx_comp = ctx.competition_index()
                        comp_db_by_cid = {int(k): int(v) for k, v in cidx_comp.database_id_by_competition_id.items()}
                    except Exception:
                        comp_db_by_cid = {}
                    try:
                        sidx = ctx.stadium_index()
                        stad_uid_by_ord = {int(k): int(v) for k, v in getattr(sidx, "uid_by_ordinal", {}).items()}
                        for sp in getattr(club_idx, "record_spans", ()) or ():
                            tso = getattr(sp, "training_stadium_ordinal", None)
                            if tso is not None:
                                tsuid = stad_uid_by_ord.get(int(tso))
                                if tsuid is not None:
                                    training_stad_by_club[int(sp.club_uid)] = int(tsuid)
                    except Exception:
                        stad_uid_by_ord = {}
                    try:
                        from fmsave.readers._common import GAME_DB_SECTION as _GDB_SEC
                        from fmsave.readers.clubs import find_club_layouts

                        schema = info.section_schemas.get(_GDB_SEC)
                        club_lays = find_club_layouts(schema, info.build)
                        status_div_by_club, team_stad_by_club, team_stad_zero_clubs = _scan_team_divisions_and_stadiums(
                            game_db,
                            club_idx.team_to_club,
                            club_idx.uid_by_club_index,
                            comp_db_by_cid,
                            stad_uid_by_ord,
                            club_lays.statuses,
                        )
                    except Exception:
                        status_div_by_club, team_stad_by_club, team_stad_zero_clubs = {}, {}, set()
                    try:
                        from fmsave._layouts import (
                            ContractLayout,
                            PersonBlockLayout,
                            StaffLayout,
                            TeamListLayout,
                            find_layout,
                        )
                        from fmsave.readers._common import GAME_DB_SECTION as _GDB_SEC

                        schema = info.section_schemas.get(_GDB_SEC)
                        build = info.build
                        staff_lay = find_layout(StaffLayout, _GDB_SEC, schema, build).layout
                        contract_lay = find_layout(ContractLayout, _GDB_SEC, schema, build).layout
                        person_lay = find_layout(PersonBlockLayout, _GDB_SEC, schema, build).layout
                        team_lay = find_layout(TeamListLayout, _GDB_SEC, schema, build).layout
                        lay_blob = _pack_mgr_scan_layout_blob(
                            staff_lay, contract_lay, person_lay, team_lay, clock_year, target_job=16
                        )
                        if lay_blob is not None:
                            name_pools = ctx.name_pools()
                            prec = ctx.player_records()

                            team_ids_arr = array("I")
                            team_cuids_arr = array("I")
                            team_slots_b = bytearray()
                            for tid, (cuid, slot) in club_idx.team_to_club.items():
                                if 0 <= int(tid) <= 0xFFFFFFFF and 0 <= int(cuid) <= 0xFFFFFFFF:
                                    team_ids_arr.append(int(tid))
                                    team_cuids_arr.append(int(cuid))
                                    team_slots_b.append(max(0, min(255, int(slot))))

                            spans_arr = array("I")
                            for sp in club_idx.record_spans[:-1]:
                                spans_arr.append(max(0, int(sp.record_start)) & 0xFFFFFFFF)
                                spans_arr.append(max(0, int(sp.record_end)) & 0xFFFFFFFF)

                            raw_pidxs = set(prec.pindexes)
                            amb_pidxs = getattr(prec, "ambiguous_pindexes", None)
                            if amb_pidxs:
                                raw_pidxs.update(amb_pidxs)
                            pidxs_sorted = sorted(int(px) for px in raw_pidxs if 0 <= int(px) <= 0xFFFFFFFF)
                            pidxs_arr = array("I", pidxs_sorted)
                            raw_mgrs = scan_club_managers_rust(
                                game_db,
                                team_ids_arr,
                                team_cuids_arr,
                                bytes(team_slots_b),
                                spans_arr,
                                pidxs_arr,
                                lay_blob,
                            )
                            fn_pool = name_pools.first_names
                            sn_pool = name_pools.surnames
                            cn_pool = name_pools.common_names

                            def _safe_pool_name(pool_obj: Any, idx_v: int) -> str | None:
                                try:
                                    return pool_obj.name_at(game_db, idx_v)
                                except Exception:
                                    return None

                            for cuid, (tslot, ca, _pa, nid, byear, bdoy, _wage, fid, sid, cid, lname) in raw_mgrs.items():
                                if tslot != 0:
                                    continue
                                cname = None
                                if cid != 0xFFFFFFFF:
                                    for pool in (cn_pool, fn_pool, sn_pool):
                                        cname = _safe_pool_name(pool, cid)
                                        if cname:
                                            break
                                if cname:
                                    full_nm = cname
                                else:
                                    fn = _safe_pool_name(fn_pool, fid) if fid != 0xFFFFFFFF else None
                                    sn = _safe_pool_name(sn_pool, sid) if sid != 0xFFFFFFFF else None
                                    parts = [p for p in (fn, sn) if p]
                                    full_nm = " ".join(parts) if parts else lname
                                if not full_nm:
                                    continue
                                if 1920 <= byear <= clock_year:
                                    if 1 <= bdoy <= 366:
                                        try:
                                            bdate = dt.date(byear, 1, 1) + dt.timedelta(days=bdoy - 1)
                                            age = clock_year - byear - (1 if (game_month, game_day) < (bdate.month, bdate.day) else 0)
                                        except ValueError:
                                            age = clock_year - byear
                                    else:
                                        age = clock_year - byear
                                    age_b = age if 18 <= age <= 95 else 255
                                else:
                                    age_b = 255
                                managers_by_club[cuid] = (full_nm, ca, age_b, nid)
                    except Exception:
                        pass
                if not used_ctx_clubs:
                    clubs_list = list(save.clubs())

                # 3. Finances, Facilities, Stadiums & Club Parent Affiliates
                try:
                    for fin in save.finances():
                        if fin.club_uid is None:
                            continue
                        cu = int(fin.club_uid)
                        bal = int(fin.balance) if fin.balance is not None else -(1 << 63)
                        tbud = int(fin.transfer_budget_remaining) if fin.transfer_budget_remaining is not None else -(1 << 63)
                        wbud = int(fin.wage_budget_weekly) if fin.wage_budget_weekly is not None else -(1 << 63)
                        fin_by_club[cu] = (bal, tbud, wbud)
                        ex = extras_by_club.setdefault(cu, {})
                        if fin.wage_budget_weekly is not None:
                            ex["wage_budget_wk"] = int(fin.wage_budget_weekly)
                        wp = getattr(fin, "wage_payroll_weekly", None)
                        if wp is not None:
                            ex["wage_payroll_wk"] = int(wp)
                        nt = getattr(fin, "net_transfers", None)
                        if nt is not None:
                            ex["net_transfers"] = int(nt)
                except Exception:
                    pass

                try:
                    for fac in save.facilities():
                        if fac.club_uid is None:
                            continue
                        cu = int(fac.club_uid)
                        ac = getattr(getattr(fac, "academy_coaching", None), "raw", 0) or 0
                        yr = getattr(getattr(fac, "youth_recruitment", None), "raw", 0) or 0
                        fac_by_club[cu] = (max(0, min(255, int(ac))), max(0, min(255, int(yr))))
                        ex = extras_by_club.setdefault(cu, {})
                        ts_uid = getattr(fac, "training_stadium_uid", None)
                        if ts_uid is not None:
                            training_stad_by_club[cu] = int(ts_uid)
                        tf = getattr(fac, "training_facilities", None)
                        yf = getattr(fac, "youth_facilities", None)
                        cf = getattr(getattr(fac, "corporate_facilities", None), "raw", None)
                        if tf is not None and int(tf) > 0:
                            ex["training_fac"] = int(tf)
                        if yf is not None and int(yf) > 0:
                            ex["youth_fac"] = int(yf)
                        if cf is not None and int(cf) > 0:
                            ex["corp_fac"] = int(cf)
                except Exception:
                    pass

                # Strict 3-tier stadium matching: Tier 1 = Team +25 home pointer, Tier 2 = fixture home_club_uids,
                # Tier 3 = owner_club_uid (excluding training pitches & other clubs' home grounds).
                try:
                    stads_by_uid: dict[int, tuple[int, int | None, int | None, int | None]] = {}
                    tier2_by_club: dict[int, tuple[int, int | None, int | None, int | None]] = {}
                    tier3_by_club: dict[int, tuple[int, int | None, int | None, int | None]] = {}
                    for st in save.stadiums():
                        tot_cap = getattr(st, "total_capacity", None)
                        cap_val = int(tot_cap) if (tot_cap is not None and int(tot_cap) > 0) else (
                            int(st.capacity) if (getattr(st, "capacity", None) is not None and int(st.capacity) > 0) else 0
                        )
                        if cap_val <= 0:
                            continue
                        seated_raw = getattr(st, "seated_capacity", None)
                        seated_v = int(seated_raw) if (seated_raw is not None and int(seated_raw) > 0) else None
                        exp_raw = getattr(st, "expansion_capacity", None)
                        exp_v = int(exp_raw) if (exp_raw is not None and int(exp_raw) > 0) else None
                        built_dt = getattr(st, "built_date", None)
                        built_yr = int(built_dt.year) if (built_dt is not None and getattr(built_dt, "year", 0) and 1800 <= int(built_dt.year) <= 2200) else None
                        st_pack = (cap_val, seated_v, exp_v, built_yr)
                        st_uid_raw = getattr(st, "uid", None)
                        st_uid = int(st_uid_raw) if st_uid_raw is not None else -1
                        if st_uid >= 0:
                            stads_by_uid[st_uid] = st_pack
                        home_cuids = [int(hcu) for hcu in (getattr(st, "home_club_uids", None) or ()) if hcu is not None]
                        for hcu in home_cuids:
                            prev = tier2_by_club.get(hcu)
                            if prev is None or cap_val > prev[0]:
                                tier2_by_club[hcu] = st_pack
                        ocu = getattr(st, "owner_club_uid", None)
                        if ocu is not None:
                            ocu_i = int(ocu)
                            if (
                                ocu_i not in team_stad_zero_clubs
                                and st_uid != training_stad_by_club.get(ocu_i, -2)
                                and (not home_cuids or ocu_i in home_cuids)
                            ):
                                prev3 = tier3_by_club.get(ocu_i)
                                if prev3 is None or cap_val > prev3[0]:
                                    tier3_by_club[ocu_i] = st_pack

                    def _set_club_stadium(ex_d: dict[str, Any], pack: tuple[int, int | None, int | None, int | None]) -> None:
                        cap_v, s_v, e_v, b_v = pack
                        ex_d["stadium_cap"] = cap_v
                        if s_v is not None:
                            ex_d["stadium_seated"] = s_v
                        else:
                            ex_d.pop("stadium_seated", None)
                        if e_v is not None:
                            ex_d["stadium_expansion"] = e_v
                        else:
                            ex_d.pop("stadium_expansion", None)
                        if b_v is not None:
                            ex_d["stadium_built"] = b_v
                        else:
                            ex_d.pop("stadium_built", None)

                    cand_cuids = set(team_stad_by_club.keys()) | set(tier2_by_club.keys()) | set(tier3_by_club.keys())
                    for cu_s in cand_cuids:
                        chosen_pack = None
                        t1_uid = team_stad_by_club.get(cu_s)
                        if t1_uid is not None:
                            chosen_pack = stads_by_uid.get(t1_uid)
                        if chosen_pack is None:
                            chosen_pack = tier2_by_club.get(cu_s)
                        if chosen_pack is None:
                            chosen_pack = tier3_by_club.get(cu_s)
                        if chosen_pack is not None:
                            _set_club_stadium(extras_by_club.setdefault(cu_s, {}), chosen_pack)
                except Exception:
                    pass

                # 4. Senior Active + Unloaded Domestic Leagues
                club_nat_map: dict[int, int] = {}
                club_rep_map: dict[int, int] = {}
                club_gender_map: dict[int, int] = {}
                for c in clubs_list:
                    cuid = int(c.uid)
                    if getattr(c, "nation_id", None) is not None:
                        club_nat_map[cuid] = int(c.nation_id)
                    if getattr(c, "reputation", None) is not None:
                        club_rep_map[cuid] = int(c.reputation)
                    gv_c = _club_gender_value(c)
                    if gv_c is not None:
                        club_gender_map[cuid] = int(gv_c)
                    pc_name = str(getattr(c, "parent_club_name", "") or "").strip()
                    if pc_name:
                        extras_by_club.setdefault(cuid, {})["parent_club"] = pc_name
                    lp_raw = getattr(c, "last_league_position", None)
                    if lp_raw is not None and 1 <= int(lp_raw) <= 200:
                        extras_by_club.setdefault(cuid, {})["last_pos"] = int(lp_raw)

                # Build clean reputation-ranked fallback names per (nation, is_women) so women's divisions never shift men's tiers
                cid_members_all: dict[int, set[int]] = {}
                for cuid_s, div_cid in status_div_by_club.items():
                    cid_members_all.setdefault(div_cid, set()).add(cuid_s)

                unnamed_cid_labels: dict[int, str] = {}
                cid_dominant_nat: dict[int, int] = {}
                try:
                    nat_divs: dict[tuple[int, bool], list[tuple[float, int, int, bool]]] = {}
                    for div_cid, mset in cid_members_all.items():
                        if len(mset) < 4:
                            continue
                        db_id = comp_db_by_cid.get(div_cid)
                        if db_id is not None and db_id in _CONTINENTAL_COMP_DB_IDS:
                            continue
                        nat_counts: dict[int, int] = {}
                        reps_sum = 0
                        reps_n = 0
                        women_cnt = 0
                        for mcu in mset:
                            nid = club_nat_map.get(mcu)
                            if nid is not None:
                                nat_counts[nid] = nat_counts.get(nid, 0) + 1
                            rv = club_rep_map.get(mcu)
                            if rv is not None and rv > 0:
                                reps_sum += rv
                                reps_n += 1
                            if club_gender_map.get(mcu) == 1:
                                women_cnt += 1
                        if not nat_counts:
                            continue
                        top_nid, top_cnt = max(nat_counts.items(), key=lambda kv: kv[1])
                        if top_cnt * 2 < len(mset):
                            continue
                        cid_dominant_nat[div_cid] = top_nid
                        avg_rep = (reps_sum / reps_n) if reps_n > 0 else 0.0
                        is_named = bool(db_id is not None and db_id in COMPETITION_DB_NAMES)
                        is_women = women_cnt * 2 > len(mset)
                        nat_divs.setdefault((top_nid, is_women), []).append((avg_rep, len(mset), div_cid, is_named))
                    used_unnamed_labels: set[str] = set()
                    for (top_nid, is_women), dlist in sorted(nat_divs.items()):
                        nat_lbl, _ = _resolve_nat_name(top_nid)
                        if not nat_lbl:
                            continue
                        dlist.sort(key=lambda x: (-x[0], -x[1], x[2]))
                        tier_i = 0
                        for _ar, _cnt, div_cid, is_named in dlist:
                            tier_i += 1
                            if not is_named:
                                while True:
                                    cand = (
                                        f"{nat_lbl} Women's Division {tier_i}"
                                        if is_women
                                        else f"{nat_lbl} Division {tier_i}"
                                    )
                                    if cand not in used_unnamed_labels:
                                        used_unnamed_labels.add(cand)
                                        unnamed_cid_labels[div_cid] = cand
                                        break
                                    tier_i += 1
                except Exception:
                    unnamed_cid_labels = {}

                try:
                    def _league_label(cid: int, member_clubs: Iterable[int]) -> str | None:
                        db_id = comp_db_by_cid.get(cid)
                        if db_id is not None:
                            if db_id in _CONTINENTAL_COMP_DB_IDS:
                                return None
                            known = COMPETITION_DB_NAMES.get(db_id)
                            if known:
                                return known
                        pre = unnamed_cid_labels.get(cid)
                        if pre:
                            return pre
                        nat_counts: dict[int, int] = {}
                        for mcu in member_clubs:
                            nid = club_nat_map.get(mcu)
                            if nid is not None:
                                nat_counts[nid] = nat_counts.get(nid, 0) + 1
                        if nat_counts:
                            top_nid, top_cnt = max(nat_counts.items(), key=lambda kv: kv[1])
                            tot_m = sum(nat_counts.values())
                            if top_cnt * 2 >= tot_m:
                                nat_lbl, _ = _resolve_nat_name(top_nid)
                                if nat_lbl:
                                    tag = f"#{db_id}" if db_id is not None else f"#{cid}"
                                    return f"{nat_lbl} League ({tag})"
                        return None

                    # Track senior-team fixtures per (competition_id, season_start_year)
                    comp_by_season: dict[tuple[int, int], dict[int, int]] = {}
                    try:
                        for fx in save.fixtures():
                            cid = getattr(fx, "competition_id", None)
                            if cid is None:
                                continue
                            ci_i = int(cid)
                            sy = int(getattr(fx, "season_start_year", 0) or 0)
                            hs = getattr(fx, "home_team_slot", 0)
                            aws = getattr(fx, "away_team_slot", 0)
                            if (hs is not None and int(hs) != 0) or (aws is not None and int(aws) != 0):
                                continue
                            m = comp_by_season.setdefault((ci_i, sy), {})
                            for cu in (getattr(fx, "home_club_uid", None), getattr(fx, "away_club_uid", None)):
                                if cu is not None:
                                    cu_i = int(cu)
                                    m[cu_i] = m.get(cu_i, 0) + 1
                    except Exception:
                        pass

                    best_season_per_comp: dict[int, tuple[tuple[int, int, int], dict[int, int]]] = {}
                    for (ci_i, sy), cmap in comp_by_season.items():
                        n_c = len(cmap)
                        if n_c < 8:
                            continue
                        tot_g = sum(cmap.values())
                        if (tot_g / max(1, n_c)) < 10.0:
                            continue
                        rank_k = (1 if sy <= clock_year else 0, sy, tot_g)
                        prev_s = best_season_per_comp.get(ci_i)
                        if prev_s is None or rank_k > prev_s[0]:
                            best_season_per_comp[ci_i] = (rank_k, cmap)

                    club_best_league: dict[int, tuple[int, int, str]] = {}  # club_uid -> (games, cid, label)
                    for ci_i, (_rk, cmap) in best_season_per_comp.items():
                        lbl = _league_label(ci_i, cmap.keys())
                        if not lbl:
                            continue
                        db_id = comp_db_by_cid.get(ci_i)
                        is_known = 1 if (db_id is not None and db_id in COMPETITION_DB_NAMES) else 0
                        for cu_i, gcnt in cmap.items():
                            prev = club_best_league.get(cu_i)
                            if prev is None or (gcnt, is_known) > (prev[0], 1 if (comp_db_by_cid.get(prev[1]) in COMPETITION_DB_NAMES) else 0):
                                club_best_league[cu_i] = (gcnt, ci_i, lbl)

                    club_best_cid: dict[int, int] = {}
                    for cu_i, (_gc, ci_i, lbl) in club_best_league.items():
                        league_by_club[cu_i] = (lbl, -1, _LIVE_PTS_NONE)
                        club_best_cid[cu_i] = ci_i
                        loaded_league_clubs.add(cu_i)

                    # Enrich with live league_tables positions & points (loaded leagues)
                    live_table_rank: dict[int, tuple[int, int]] = {}
                    try:
                        for lt in save.league_tables():
                            rows = getattr(lt, "rows", ()) or ()
                            if len(rows) < 6:
                                continue
                            sr_rows = [
                                r for r in rows
                                if getattr(r, "club_uid", None) is not None
                                and (getattr(r, "team_slot", 0) is None or int(getattr(r, "team_slot", 0)) == 0)
                            ]
                            if len(sr_rows) < 6 or len(sr_rows) * 2 < len(rows):
                                continue
                            cid_raw = getattr(lt, "competition_id", None)
                            cid_i = int(cid_raw) if cid_raw is not None else -1
                            if cid_i >= 0 and comp_db_by_cid.get(cid_i) in _CONTINENTAL_COMP_DB_IDS:
                                continue
                            member_cuids = [int(r.club_uid) for r in sr_rows]
                            lbl = getattr(lt, "competition_name", None) or (
                                _league_label(cid_i, member_cuids) if cid_i >= 0 else None
                            )
                            if not lbl:
                                continue
                            max_played = max((int(getattr(r, "played", 0) or 0) for r in sr_rows), default=0)
                            t_rank = (max_played, len(sr_rows))
                            for r in sr_rows:
                                cu_i = int(r.club_uid)
                                pos_raw = getattr(r, "position", None)
                                pos_v = int(pos_raw) if (pos_raw is not None and 1 <= int(pos_raw) <= 200) else -1
                                pts_raw = getattr(r, "points", None)
                                pts_v = max(-32767, min(32767, int(pts_raw))) if (pos_v > 0 and pts_raw is not None) else _LIVE_PTS_NONE
                                existing = league_by_club.get(cu_i)
                                if existing is not None:
                                    if cid_i >= 0 and club_best_cid.get(cu_i) == cid_i and pos_v > 0:
                                        prev_rk = live_table_rank.get(cu_i)
                                        if prev_rk is None or t_rank >= prev_rk:
                                            league_by_club[cu_i] = (existing[0], pos_v, pts_v)
                                            live_table_rank[cu_i] = t_rank
                                elif len(sr_rows) >= 8:
                                    league_by_club[cu_i] = (lbl, pos_v, pts_v)
                                    loaded_league_clubs.add(cu_i)
                                    if cid_i >= 0:
                                        club_best_cid[cu_i] = cid_i
                                    if pos_v > 0:
                                        live_table_rank[cu_i] = t_rank
                    except Exception:
                        pass

                    # 4b. Fill ALL unloaded clubs' real domestic divisions from Team table + 13!
                    for cu_i, div_cid in status_div_by_club.items():
                        if cu_i in league_by_club:
                            continue
                        mset = cid_members_all.get(div_cid)
                        if not mset or len(mset) < 4:
                            continue
                        dom_nid = cid_dominant_nat.get(div_cid)
                        club_nid = club_nat_map.get(cu_i)
                        if dom_nid is not None and club_nid is not None and club_nid != dom_nid:
                            continue
                        lbl = _league_label(div_cid, mset)
                        if lbl:
                            league_by_club[cu_i] = (lbl, -1, _LIVE_PTS_NONE)
                except Exception:
                    pass

            if ctx is not None:
                try:
                    from fmsave.readers._common import GAME_DB_SECTION
                except Exception:
                    GAME_DB_SECTION = None
                if GAME_DB_SECTION is not None:
                    if getattr(ctx, "_competition_names", None) is None:
                        try:
                            ctx._competition_names = {}
                        except Exception:
                            pass
                    # Hold ONE single game_db section loan across ALL steps (no 4x re-decompression!)
                    with ctx.section(GAME_DB_SECTION) as game_db:
                        _extract_all(game_db)
                else:
                    _extract_all(None)
            else:
                _extract_all(None)

            # 5. Pack flat binary ClubMetaBlock for Rust
            i64_min = -(1 << 63)
            parts: list[bytes] = [struct.pack("<I", len(clubs_list))]
            pack_rec = _CLUB_META_REC_STRUCT.pack
            pack_u16 = struct.Struct("<H").pack

            def _pstr(s: str) -> bytes:
                b = (s or "").encode("utf-8", errors="replace")[:65535]
                return pack_u16(len(b)) + b

            nat_cache: dict[int, tuple[str, str]] = {}
            for c in clubs_list:
                cuid = int(c.uid)
                rep = int(c.reputation) if getattr(c, "reputation", None) is not None else -1
                nid_raw = getattr(c, "nation_id", None)
                nid = int(nid_raw) if nid_raw is not None else -1
                if nid >= 0:
                    nm_pair = nat_cache.get(nid)
                    if nm_pair is None:
                        nm_pair = _resolve_nat_name(nid)
                        nat_cache[nid] = nm_pair
                    nat_name, nat_key = nm_pair
                else:
                    nat_name, nat_key = "", ""

                g_val = _club_gender_value(c)
                gender = -1 if g_val is None else int(g_val)
                last_pos_raw = getattr(c, "last_league_position", None)
                last_pos = int(last_pos_raw) if (last_pos_raw is not None and 1 <= int(last_pos_raw) <= 200) else -1

                lg_info = league_by_club.get(cuid)
                if lg_info is not None:
                    lg_name, live_pos, live_pts = lg_info
                else:
                    lg_name, live_pos, live_pts = "", -1, _LIVE_PTS_NONE

                bal, tbud, wbud = fin_by_club.get(cuid, (i64_min, i64_min, i64_min))
                ac, yr = fac_by_club.get(cuid, (0, 0))

                is_human = cuid in human_mgr_by_club
                if managed_club_uid is not None:
                    is_managed = cuid == int(managed_club_uid)
                else:
                    is_managed = is_human and len(human_mgr_by_club) == 1
                if is_human or is_managed:
                    is_human = True
                    mgr_name = human_mgr_by_club.get(cuid) or "Human Manager"
                    mgr_ca, mgr_age, mgr_nid = -1, 255, -1
                elif cuid in managers_by_club:
                    mgr_name, mgr_ca, mgr_age, mgr_nid = managers_by_club[cuid]
                else:
                    mgr_name, mgr_ca, mgr_age, mgr_nid = "", -1, 255, -1

                flags_b = (
                    (1 if is_managed else 0)
                    | (2 if (cuid in loaded_league_clubs or bal != i64_min) else 0)
                    | (4 if is_human else 0)
                )
                bg_rgb, fg_rgb = colors_by_club.get(cuid, (_CLUB_COLOR_NONE, _CLUB_COLOR_NONE))
                parts.append(pack_rec(
                    cuid, rep, nid, gender, last_pos, live_pos, live_pts,
                    bal, tbud, wbud, ac, yr, mgr_ca, mgr_age, mgr_nid, flags_b, 0,
                    bg_rgb, fg_rgb,
                ))
                parts.append(_pstr(str(getattr(c, "name", "") or "")))
                parts.append(_pstr(str(getattr(c, "short_name", "") or "")))
                parts.append(_pstr(nat_name))
                parts.append(_pstr(nat_key))
                parts.append(_pstr(lg_name))
                parts.append(_pstr(mgr_name))

            return b"".join(parts), extras_by_club


def build_clubs_meta_blob(
    path: Path | None,
    expected_source_key: str,
    *,
    managed_club_uid: int | None = None,
    reader: Any = core_analyze.fmsave,
) -> bytes:
    """Backwards-compatible wrapper returning packed Rust ClubMetaBlock bytes."""
    blob, _extras = build_clubs_meta_and_extras(
        path,
        expected_source_key,
        managed_club_uid=managed_club_uid,
        reader=reader,
    )
    return blob


def attach_clubs_meta_to_store(
    store: Any,
    path: Path | None,
    expected_source_key: str,
    *,
    managed_club_uid: int | None = None,
    reader: Any = core_analyze.fmsave,
) -> int:
    """Attach rich club metadata blob to Rust FmStore (minimal fallback ONLY for .db saves)."""
    if path is None or path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
        fb = build_fallback_clubs_meta_blob(managed_club_uid)
        return store.attach_clubs_meta(fb)
    blob = build_clubs_meta_blob(
        path,
        expected_source_key,
        managed_club_uid=managed_club_uid,
        reader=reader,
    )
    if not blob:
        return -1
    return store.attach_clubs_meta(blob)


def main(args: list[str]) -> int:
    if args and args[0] == "--season-history-pipe" and len(args) >= 2:
        sys.dont_write_bytecode = bool(sys.flags.dont_write_bytecode)
        raw_out = sys.stdout.buffer
        sys.stdout = sys.stderr
        save_p = Path(args[1]).expanduser()
        exp_key = args[2] if len(args) >= 3 else ""
        if not save_p.is_file():
            print("Save file not found on disk. Reload the save to inspect past seasons.", file=sys.stderr)
            return 2
        try:
            eff_key = exp_key or source_key(save_p, core_analyze.fmsave)
            res = extract_season_history_bundles(save_p, eff_key, reader=core_analyze.fmsave)
            blob = pack_season_history_wire(res)
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 2
        raw_out.write(blob)
        raw_out.flush()
        return 0
    if args and args[0] in ("--clubs-meta-pipe", "--clubs-meta-v2-pipe") and len(args) >= 2:
        is_v2 = args[0] == "--clubs-meta-v2-pipe"
        sys.dont_write_bytecode = bool(sys.flags.dont_write_bytecode)
        raw_out = sys.stdout.buffer
        sys.stdout = sys.stderr
        save_p = Path(args[1]).expanduser()
        exp_key = args[2] if len(args) >= 3 else ""
        mc_raw = args[3] if len(args) >= 4 else "-1"
        mc_uid = int(mc_raw) if (mc_raw.lstrip("-").isdigit() and int(mc_raw) >= 0) else None
        extras: dict[int, dict[str, Any]] = {}
        if save_p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            blob = build_fallback_clubs_meta_blob(mc_uid)
        else:
            if not save_p.is_file():
                print("Save file not found on disk. Reload the save to inspect Clubs.", file=sys.stderr)
                return 2
            if exp_key and source_key(save_p, core_analyze.fmsave) != exp_key:
                print("The save file changed on disk. Reload the save to inspect Clubs.", file=sys.stderr)
                return 2
            blob, extras = build_clubs_meta_and_extras(save_p, exp_key, managed_club_uid=mc_uid, reader=core_analyze.fmsave)
            if not blob:
                print("Could not extract Clubs metadata from the save file.", file=sys.stderr)
                return 2
        out_bytes = pack_clubs_meta_v2_wire(blob, extras) if is_v2 else blob
        raw_out.write(out_bytes)
        raw_out.flush()
        return 0
    if args and args[0] == "--check-compat":
        import rust_bridge

        sys.dont_write_bytecode = bool(sys.flags.dont_write_bytecode)
        res = rust_bridge.check_save_parser_compatibility()
        print(json.dumps(res))
        return 0
    if args and args[0] == "--db-pipe" and len(args) >= 2:
        from compact_store import CompactPlayerStore

        sys.dont_write_bytecode = bool(sys.flags.dont_write_bytecode)
        raw_out = sys.stdout.buffer
        sys.stdout = sys.stderr
        store = CompactPlayerStore.from_sqlite(Path(args[1]).expanduser())
        wire = store.to_wire_bytes()
        raw_out.write(wire)
        raw_out.flush()
        return 0
    if args and args[0] == "--export-pipe" and len(args) >= 2:
        from compact_store import CompactPlayerStore, _WIRE_MAGIC

        sys.dont_write_bytecode = bool(sys.flags.dont_write_bytecode)
        payload = sys.stdin.buffer.read()
        export_cfg: dict[str, Any] | None = None
        if len(payload) < 4:
            raise ValueError("Empty --export-pipe payload")
        if payload[: len(_WIRE_MAGIC)] == _WIRE_MAGIC:
            wire = payload
        else:
            cfg_len = struct.unpack_from("<I", payload, 0)[0]
            if 4 + cfg_len > len(payload):
                raise ValueError("Truncated --export-pipe payload")
            cfg_b = payload[4 : 4 + cfg_len]
            wire = payload[4 + cfg_len :]
            if cfg_b:
                export_cfg = json.loads(cfg_b.decode("utf-8", errors="replace"))
        store = CompactPlayerStore.from_wire_bytes(wire)
        saved = store.export_sqlite(Path(args[1]).expanduser(), config=export_cfg)
        size_bytes = saved.stat().st_size if saved.is_file() else 0
        print(json.dumps({"ok": True, "path": str(saved), "name": saved.name, "player_count": store.count, "size_bytes": size_bytes}))
        return 0
    path_s, inc_flag, db_s = args[:3]
    parser_mode = args[3] if len(args) > 3 else None
    stdin_raw = sys.stdin.buffer.read()
    stdin_txt = stdin_raw.decode("utf-8", errors="replace") if stdin_raw else ""
    config = json.loads(stdin_txt) if stdin_txt.strip() else core_analyze.load_config(LOGIC_DIR / "config.json")
    save_path = Path(path_s).expanduser()
    reader = core_analyze.fmsave
    sys.dont_write_bytecode = bool(sys.flags.dont_write_bytecode)
    if db_s in ("--mem-pipe", "-"):
        raw_out = sys.stdout.buffer
        sys.stdout = sys.stderr
        store, *_ = import_save_to_compact_store(
            save_path,
            source_key(save_path, reader),
            inc_flag == "1",
            config,
            reader,
            parser_mode=parser_mode,
        )
        wire = store.to_wire_bytes()
        raw_out.write(wire)
        raw_out.flush()
        return 0
    import_save(
        save_path,
        source_key(save_path, reader),
        inc_flag == "1",
        config,
        Path(db_s),
        reader,
        parser_mode=parser_mode,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

