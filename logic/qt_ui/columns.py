# language: Python 3.11+, file: logic/qt_ui/columns.py, target: Canonical column catalog, presets, privacy visibility, and currency helpers
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import analyze as core_analyze


@dataclass(frozen=True, slots=True)
class ColDef:
    key: str
    cat: str
    server: str
    label: str
    num: bool = False
    center: bool = False
    money: bool = False
    def_w: int = 76
    min_w: int = 48
    modal_label: str = ""
    attr_name: str = ""
    role_id: str = ""
    tip_title: str = ""
    tip_body: str = ""

    @property
    def display_modal_label(self) -> str:
        return self.modal_label or self.label


ALL_ATTR_NAMES: tuple[str, ...] = (
    # Technical (FM A-Z)
    "Corners", "Crossing", "Dribbling", "Finishing", "First Touch", "Free Kick Taking", "Heading",
    "Long Shots", "Long Throws", "Marking", "Passing", "Penalty Taking", "Tackling", "Technique",
    # Mental (FM A-Z; Determination is in BASE_COLS)
    "Aggression", "Anticipation", "Bravery", "Composure", "Concentration", "Decisions", "Flair",
    "Leadership", "Off the Ball", "Positioning", "Teamwork", "Vision", "Work Rate",
    # Physical (FM A-Z)
    "Acceleration", "Agility", "Balance", "Jumping Reach", "Natural Fitness", "Pace", "Stamina", "Strength",
    # Goalkeeping (FM A-Z)
    "Aerial Reach", "Command of Area", "Communication", "Eccentricity", "Handling", "Kicking",
    "One vs One", "Punching", "Reflexes", "Rushing Out (Tendency)", "Throwing",
)

SHORT_LABEL: dict[str, str] = {
    "Acceleration": "Acc", "Jumping Reach": "Jmp", "Natural Fitness": "NatFit", "Work Rate": "Wor",
    "Off the Ball": "OTB", "Positioning": "PosAt", "First Touch": "1stT", "Free Kick Taking": "FK",
    "Long Shots": "LngSh", "Long Throws": "LngTh", "Penalty Taking": "Pen", "One vs One": "1v1",
    "Aerial Reach": "Aer", "Command of Area": "Cmd", "Communication": "Comm", "Rushing Out (Tendency)": "Rush",
}

_PHYS_SET = frozenset({"Pace", "Acceleration", "Stamina", "Jumping Reach", "Strength", "Balance", "Agility", "Natural Fitness"})
_GK_SET = frozenset({"Reflexes", "Handling", "One vs One", "Aerial Reach", "Command of Area", "Communication", "Kicking", "Throwing", "Rushing Out (Tendency)", "Punching", "Eccentricity"})
_TECH_SET = frozenset({"Dribbling", "Finishing", "First Touch", "Passing", "Technique", "Crossing", "Marking", "Tackling", "Heading", "Long Shots", "Corners", "Free Kick Taking", "Long Throws", "Penalty Taking"})


def _attr_cat(name: str) -> str:
    if name in _PHYS_SET:
        return "Physical"
    if name in _GK_SET:
        return "Goalkeeping"
    if name in _TECH_SET:
        return "Technical"
    return "Mental"


BASE_COLS: tuple[ColDef, ...] = (
    ColDef("name", "Bio", "name", "Name", False, False, False, 205, 110, tip_title="Player Name", tip_body="Display name from save. Left-click row to open expanded profile; Ctrl+click to add/remove Shortlist; right-click row to copy name; click header to sort A-Z / Z-A."),
    ColDef("uid", "Bio", "uid", "UID", True, False, False, 98, 72, tip_title="Unique ID", tip_body="FM27 database Unique ID matching in-game Unique ID and F8/F9 export columns."),
    ColDef("age", "Bio", "age", "Age", True, False, False, 60, 48, tip_title="Age", tip_body="Player age at current save date."),
    ColDef("birth_date", "Bio", "birth_date", "DOB", False, False, False, 98, 78, tip_title="Date of Birth", tip_body="Player birth date stored in the save."),
    ColDef("nation", "Bio", "nation", "Nation", False, True, False, 92, 66, tip_title="Nationality", tip_body="Primary and secondary nationality flags. Click the Nation filter button below the header to filter by country."),
    ColDef("club", "Bio", "club", "Club", False, False, False, 144, 84, tip_title="Club", tip_body="Current club holding the player's registration."),
    ColDef("positions", "Bio", "positions", "Pos", False, False, False, 122, 70, tip_title="Playable Positions", tip_body="Positions >= Min Natural Pos Rating (default 15 = Accomplished). Click the Pos filter below header to filter."),
    ColDef("height_cm", "Bio", "height_cm", "Height", True, False, False, 86, 64, tip_title="Height", tip_body="Player height (cm or feet & inches — switch unit in Settings → Theme & Display)."),
    ColDef("left_foot", "Bio", "left_foot", "L Foot", True, False, False, 64, 50, tip_title="Left Foot (1-20)", tip_body="Left foot proficiency (1-20)."),
    ColDef("right_foot", "Bio", "right_foot", "R Foot", True, False, False, 64, 50, tip_title="Right Foot (1-20)", tip_body="Right foot proficiency (1-20)."),
    ColDef("skill_count", "Bio", "skill_count", "SS", True, True, False, 68, 58, modal_label="Special Skills", tip_title="Special Skills (SS)", tip_body="Number of player special skills (preferred moves). Hover a cell or open the player profile to see all skills written out."),

    ColDef("wage_yr", "Money & Contract", "wage_yr", "Wage/yr", True, False, True, 108, 82, tip_title="Yearly Wage", tip_body="Annualized contract salary (weekly save wage × 52) in selected currency. Filter supports K/M (e.g. 1.5M)."),
    ColDef("wage_mo", "Money & Contract", "wage_mo", "Wage/mo", True, False, True, 108, 80, tip_title="Monthly Wage", tip_body="Monthly contract salary (yearly wage ÷ 12) in selected currency. Filter supports K/M (e.g. 250K)."),
    ColDef("wage_wk", "Money & Contract", "wage_wk", "Wage/wk", True, False, True, 104, 78, tip_title="Weekly Wage", tip_body="Weekly contract salary in selected currency. Filter supports K/M (e.g. 30K)."),
    ColDef("value", "Money & Contract", "value", "Value", True, False, True, 108, 82, tip_title="Transfer Value", tip_body="Estimated player transfer value in selected currency. Filter supports K/M (e.g. 5M)."),
    ColDef("release_clause", "Money & Contract", "release_clause", "Release Clause", True, False, True, 114, 86, modal_label="Release Clause", tip_title="Minimum Fee Release Clause", tip_body="Active minimum fee release clause from the player's contract (in selected currency), or — if none. Hover a cell for clause details (e.g. Foreign / Domestic / Relegation). Filter supports K/M (e.g. 20M)."),
    ColDef("contract_end", "Money & Contract", "contract_end", "Expires", False, False, False, 94, 76, tip_title="Contract Expiry Date", tip_body="End date of the player's current contract."),
    ColDef("squad_status", "Money & Contract", "squad_status", "Agreed Time", False, False, False, 120, 80, tip_title="Agreed Playing Time", tip_body="Squad status agreed in current contract."),
    ColDef("on_loan", "Money & Contract", "on_loan", "Loan", False, True, False, 56, 46, tip_title="On Loan", tip_body="Shows 'Loan' if player is currently on loan (loaned players are also subtly tinted in the Name column)."),

    ColDef("caps", "Match Stats", "caps", "Caps", True, False, False, 56, 44, tip_title="International Caps (Save Stats)", tip_body="International appearances recorded in the save's player season stats."),
    ColDef("apps", "Match Stats", "apps", "Apps", True, False, False, 56, 44, tip_title="Season Appearances (Save Stats)", tip_body="Current-season club appearances (starts + subs) from save season stats."),
    ColDef("goals", "Match Stats", "goals", "Goals", True, False, False, 56, 44, tip_title="Season Goals", tip_body="Goals recorded in current-season stats."),
    ColDef("assists", "Match Stats", "assists", "Ast", True, False, False, 54, 44, tip_title="Season Assists", tip_body="Assists recorded in current-season stats."),
    ColDef("avg_rating", "Match Stats", "avg_rating", "AvgR", True, False, False, 60, 48, tip_title="Season Average Rating", tip_body="Current-season match average rating."),

    ColDef("ca", "Hidden & Dev", "ca", "CA", True, False, False, 62, 48, tip_title="Current Ability (Hidden, 1-200)", tip_body="Hidden Current Ability read directly from the .fm save."),
    ColDef("pa", "Hidden & Dev", "pa", "PA", True, False, False, 62, 48, tip_title="Potential Ability (Hidden, 1-200)", tip_body="Hidden Potential Ability ceiling read directly from the .fm save."),
    ColDef("gap", "Hidden & Dev", "gap", "Gap", True, False, False, 62, 48, tip_title="Remaining Headroom (PA - CA)", tip_body="Points left between Current Ability and Potential Ability."),
    ColDef("dev_pct", "Hidden & Dev", "dev_pct", "Dev%", True, False, False, 74, 56, tip_title="Development Probability (0-100%)", tip_body="Empirical (Default): gap-independent rate using Professionalism (<7 floor, 2× weight), Ambition, Determination, Natural Fitness, Age & GK +2.5yr shift (excludes Work Rate & Injury Proneness). Legacy mode available in Settings & Formulas."),
    ColDef("ga_dev_pct", "Hidden & Dev", "ga_dev_pct", "GADev%", True, False, False, 78, 58, tip_title="Gap-Aware Dev% (0-100%)", tip_body="Always gap-aware development probability: scales odds by remaining (PA - CA) headroom using active Dev Calc Mode."),
    ColDef("proj_ca", "Hidden & Dev", "proj_ca", "Proj CA", True, False, False, 74, 56, tip_title="Projected CA", tip_body="Expected realized CA under active Dev Calc Mode (capped at PA; Empirical uses truncated capacity expectation, Legacy uses CA + Gap × Dev%/100)."),
    ColDef("det", "Hidden & Dev", "det", "Det", True, False, False, 58, 48, tip_title="Determination (1-20)", tip_body="Secondary CA development driver (~0.5× Professionalism) and small match check modifier (+5.85%, flat >16)."),
    ColDef("work_rate", "Hidden & Dev", "work_rate", "Wor", True, False, False, 58, 48, tip_title="Work Rate (1-20)", tip_body="Strict floor stat: 1→4 captures ~81% of value, flat 9-20 (zero bonus above 12; zero CA dev weight in Empirical mode)."),
    ColDef("inj", "Hidden & Dev", "inj", "InjPr", True, False, False, 60, 48, tip_title="Injury Proneness (Hidden, 1-20)", tip_body="Lower is better (<=6 durable, >=14 fragile). Shown for scouting only — excluded from Empirical Dev%."),
    ColDef("prof", "Hidden & Dev", "prof", "Prof", True, False, False, 58, 48, tip_title="Professionalism (Hidden, 1-20)", tip_body="Strongest hidden CA growth driver (~2× Det/Amb, severe floor <7) plus direct match-engine low-end floor <10."),
    ColDef("amb", "Hidden & Dev", "amb", "Amb", True, False, False, 52, 44, tip_title="Ambition (Hidden, 1-20)", tip_body="Hidden personality drive to maximize potential; active in Dev% alongside Professionalism."),
    ColDef("pres", "Hidden & Dev", "pres", "Pres", True, False, False, 52, 44, tip_title="Pressure (Hidden, 1-20)", tip_body="FM27 #1 hidden match stat (1 = -0.68 real ppg; +20.5% Home, >54% in 1→4, flat >14 for non-attackers)."),
    ColDef("cons", "Hidden & Dev", "cons", "Cons", True, False, False, 52, 44, tip_title="Consistency (Hidden, 1-20)", tip_body="Season-long match rating driver (+0.02 avg rating/pt; Home +8.4%; rises +1/yr from age 23+)."),
    ColDef("imp_m", "Hidden & Dev", "imp_m", "ImpM", True, False, False, 54, 44, tip_title="Important Matches (Hidden, 1-20)", tip_body="Situational big-game modifier (minor +8 weight on GK; tie-breaker in Empirical mode)."),
    ColDef("loyalty", "Hidden & Dev", "loyalty", "Loy", True, False, False, 52, 44, tip_title="Loyalty (Hidden, 1-20)", tip_body="Likelihood to stay at club / reject rivals."),
    ColDef("adaptability", "Hidden & Dev", "adaptability", "Adap", True, False, False, 52, 44, tip_title="Adaptability (Hidden, 1-20)", tip_body="How fast player settles abroad."),
    ColDef("sportsmanship", "Hidden & Dev", "sportsmanship", "Sport", True, False, False, 54, 44, tip_title="Sportsmanship (Hidden, 1-20)", tip_body="Fair play behavior."),
    ColDef("temperament", "Hidden & Dev", "temperament", "Temp", True, False, False, 54, 44, tip_title="Temperament (Hidden, 1-20)", tip_body="Emotional control / disciplinary risk."),
    ColDef("controversy", "Hidden & Dev", "controversy", "Cont", True, False, False, 52, 44, tip_title="Controversy (Hidden, 1-20)", tip_body="Lower is calmer in media/locker room."),
    ColDef("versatility", "Hidden & Dev", "versatility", "Vers", True, False, False, 52, 44, tip_title="Versatility (Hidden, 1-20)", tip_body="Ease of learning new positions."),
    ColDef("dirtiness", "Hidden & Dev", "dirtiness", "Dirt", True, False, False, 52, 44, tip_title="Dirtiness (Hidden, 1-20)", tip_body="Tendency to commit cynical fouls / cards."),

    ColDef("rep_current", "Reputation", "rep_current", "Curr Rep", True, False, False, 76, 58, modal_label="Current Reputation", tip_title="Current Reputation (1-10,000)", tip_body="Player's current overall reputation in FM27 (1-10,000). Primary reputation figure used to rank player stature."),
    ColDef("rep_home", "Reputation", "rep_home", "Home Rep", True, False, False, 76, 58, modal_label="Home Reputation", tip_title="Home Reputation (1-10,000)", tip_body="Player's domestic reputation within their home nation/league in FM27 (1-10,000)."),
    ColDef("rep_world", "Reputation", "rep_world", "World Rep", True, False, False, 78, 58, modal_label="World Reputation", tip_title="World Reputation (1-10,000)", tip_body="Player's international / worldwide reputation in FM27 (1-10,000)."),
    ColDef("club_reputation", "Reputation", "club_reputation", "Club Rep", True, False, False, 76, 58, modal_label="Club Reputation", tip_title="Club Reputation (1-10,000)", tip_body="Reputation of the player's current registered club (1-10,000), or blank for free agents."),
    ColDef("rep_bucket", "Reputation", "rep_bucket", "Rep Bkt", True, False, False, 68, 52, modal_label="Reputation Bucket", tip_title="Reputation Bucket (0-200)", tip_body="Coarse reputation bucket stored in the save header (0-200). Use Current Reputation for exact ranking."),

    ColDef("best_ip_score", "DWRS Roles", "best_ip", "Best IP", True, False, False, 108, 78, tip_title="Best Natural In-Possession Role (0-100)", tip_body="Highest DWRS FM27 score among natural/accomplished In-Possession roles."),
    ColDef("best_oop_score", "DWRS Roles", "best_oop", "Best OOP", True, False, False, 112, 78, tip_title="Best Natural Out-of-Possession Role (0-100)", tip_body="Highest DWRS FM27 score among natural/accomplished Out-of-Possession roles."),
    ColDef("pure_ip_score", "DWRS Roles", "pure_ip", "Pure IP", True, False, False, 106, 78, tip_title="Pure Rating Best IP (Retraining)", tip_body="Best IP role ignoring position familiarity (outfield-only for outfielders; GK-only for GKs)."),
    ColDef("pure_oop_score", "DWRS Roles", "pure_oop", "Pure OOP", True, False, False, 110, 78, tip_title="Pure Rating Best OOP (Retraining)", tip_body="Best OOP role ignoring position familiarity (outfield-only for outfielders; GK-only for GKs)."),
)

STATIC_COLS: tuple[ColDef, ...] = BASE_COLS + tuple(
    ColDef(
        key=f"attr:{name}",
        cat=_attr_cat(name),
        server=f"attr:{name}",
        label=SHORT_LABEL.get(name, name),
        num=True,
        def_w=54,
        min_w=44,
        modal_label=name,
        attr_name=name,
        tip_title=f"{name} (1-20)",
        tip_body=f"Visible {_attr_cat(name).lower()} attribute read from the save. Click header to sort highest/lowest.",
    )
    for name in ALL_ATTR_NAMES
)

COL_PRESETS: dict[str, list[str]] = {
    "default": [
        "name", "skill_count", "positions", "age", "club", "height_cm", "nation",
        "wage_yr", "value", "release_clause", "ca", "gap", "pa", "prof", "inj",
        "left_foot", "right_foot", "dev_pct", "ga_dev_pct",
    ],
    "scouting": ["name", "age", "nation", "club", "positions", "ca", "pa", "dev_pct", "ga_dev_pct", "proj_ca", "prof", "amb", "pres", "cons", "inj", "best_ip_score", "best_oop_score", "pure_ip_score", "value", "wage_yr"],
    "wonderkid": ["name", "age", "nation", "club", "positions", "ca", "pa", "gap", "dev_pct", "ga_dev_pct", "proj_ca", "prof", "amb", "det", "pres", "inj", "value", "contract_end"],
    "compact": ["name", "age", "positions", "ca", "pa", "dev_pct", "proj_ca", "best_ip_score", "value"],
}

STRICT_ROLE_GROUPS: tuple[dict[str, Any], ...] = (
    {"id": "GK-IP", "display_id": "GK", "name": "Goalkeeper", "members": ("GK-IP", "GK-OOP", "SK", "BGK", "NGK", "LHK")},
    {"id": "CB-IP", "display_id": "CB", "name": "Centre-Back", "members": ("CB-IP", "CB-OOP", "WCB-IP", "WCB-OOP", "BCB", "NCB", "ACB", "OCB", "CCB", "SCB", "CWD", "SWD")},
    {"id": "FB-IP", "display_id": "FB/WB", "name": "Full-Back / Wing-Back", "members": ("FB-IP", "FB-OOP", "WB-IP", "WB-OOP", "PWB-IP", "PWB-OOP", "IFB", "IWB", "AWB", "HFB", "PFB", "HWB")},
    {"id": "DM-IP", "display_id": "DM", "name": "Defensive Midfielder", "members": ("DM-IP", "DM-OOP", "DLP", "HB", "BBM", "BBP", "DDM", "PDM", "SDM", "WDM")},
    {"id": "CM-IP", "display_id": "CM", "name": "Central Midfielder", "members": ("CM-IP", "CM-OOP", "WCM-IP", "WCM-OOP", "MPM", "PCM", "SCM")},
    {"id": "WM", "display_id": "WM", "name": "Wide Midfielder", "members": ("WM", "WMF", "TWM", "OWM")},
    {"id": "W-IP", "display_id": "WM/W", "name": "Wide Midfielder / Winger (IP)", "members": ("W-IP", "IW", "PW")},
    {"id": "AM-IP", "display_id": "CM/AM", "name": "Central / Attacking Midfielder (IP)", "members": ("AM-IP", "AP", "CHM")},
    {"id": "AM-OOP", "display_id": "AM/W", "name": "Attacking Midfielder / Winger", "members": ("W-OOP", "IOW", "IF", "WFD", "TW", "WOW", "AM-OOP", "FR", "SS", "OAM", "SAM", "TAM")},
    {"id": "CFD-IP", "display_id": "ST", "name": "Striker", "members": ("CFD-IP", "CFD-OOP", "DLF", "CHF", "F9", "P", "TF", "OCF", "SCF", "TCF")},
)
STRICT_GROUP_BY_MEMBER: dict[str, dict[str, Any]] = {
    m: g for g in STRICT_ROLE_GROUPS for m in g["members"]
}

PRIVACY_HIDDEN_ATTR_META: tuple[tuple[str, str, str, bool], ...] = (
    ("prof", "Professionalism", "Match & Growth", True),
    ("amb", "Ambition", "Growth", True),
    ("pres", "Pressure", "Match Engine", True),
    ("cons", "Consistency", "Match Engine", True),
    ("imp_m", "Important Matches", "Match Engine", True),
    ("inj", "Injury Proneness", "Durability", True),
    ("loyalty", "Loyalty", "Personality", False),
    ("adaptability", "Adaptability", "Personality", False),
    ("sportsmanship", "Sportsmanship", "Match & Fair Play", False),
    ("temperament", "Temperament", "Personality", False),
    ("controversy", "Controversy", "Personality", False),
    ("versatility", "Versatility", "Retraining", False),
    ("dirtiness", "Dirtiness", "Discipline", False),
)
HIDDEN_NAME_TO_KEY: dict[str, str] = {name: key for key, name, _, _ in PRIVACY_HIDDEN_ATTR_META}
REP_KEYS: frozenset[str] = frozenset({"rep_current", "rep_home", "rep_world", "rep_bucket", "club_reputation"})

ATTR_GROUPS_OUTFIELD: dict[str, tuple[str, ...]] = {
    "Technical": ("Corners", "Crossing", "Dribbling", "Finishing", "First Touch", "Free Kick Taking", "Heading", "Long Shots", "Long Throws", "Marking", "Passing", "Penalty Taking", "Tackling", "Technique"),
    "Mental": ("Aggression", "Anticipation", "Bravery", "Composure", "Concentration", "Decisions", "Determination", "Flair", "Leadership", "Off the Ball", "Positioning", "Teamwork", "Vision", "Work Rate"),
    "Physical": ("Acceleration", "Agility", "Balance", "Jumping Reach", "Natural Fitness", "Pace", "Stamina", "Strength"),
    "Hidden": ("Adaptability", "Ambition", "Consistency", "Controversy", "Dirtiness", "Important Matches", "Injury Proneness", "Loyalty", "Pressure", "Professionalism", "Sportsmanship", "Temperament", "Versatility"),
}
ATTR_GROUPS_GK: dict[str, tuple[str, ...]] = {
    "Goalkeeping": ("Aerial Reach", "Command of Area", "Communication", "Eccentricity", "First Touch", "Handling", "Kicking", "One vs One", "Passing", "Punching", "Reflexes", "Rushing Out (Tendency)", "Throwing"),
    "Mental": ("Aggression", "Anticipation", "Bravery", "Composure", "Concentration", "Decisions", "Determination", "Flair", "Leadership", "Off the Ball", "Positioning", "Teamwork", "Vision", "Work Rate"),
    "Physical": ("Acceleration", "Agility", "Balance", "Jumping Reach", "Natural Fitness", "Pace", "Stamina", "Strength"),
    "Hidden": ("Adaptability", "Ambition", "Consistency", "Controversy", "Dirtiness", "Important Matches", "Injury Proneness", "Loyalty", "Pressure", "Professionalism", "Sportsmanship", "Temperament", "Versatility"),
}

POS_GROUP_ORDER: tuple[tuple[str, str], ...] = (
    ("GK", "Goalkeeper"),
    ("CB", "Centre-Back"),
    ("FB/WB", "Full / Wing-Back"),
    ("DM", "Defensive Mid"),
    ("CM", "Central Mid"),
    ("WM", "Wide Mid"),
    ("WM/W", "Wide Mid / Wing"),
    ("CM/AM", "Central / Att Mid"),
    ("AM/W", "AM / Winger"),
    ("ST", "Striker"),
)


def build_col_catalog(roles: list[dict[str, Any]]) -> tuple[list[ColDef], dict[str, ColDef]]:
    cols = list(STATIC_COLS)
    for r in roles:
        rid = str(r["id"])
        rname = str(r.get("name") or rid)
        is_oop = r.get("phase") == "oop"
        phase = "OOP" if is_oop else "IP"
        phase_full = "Out-of-Possession" if is_oop else "In-Possession"
        grp = STRICT_GROUP_BY_MEMBER.get(rid)
        parts = [f"DWRS FM27 {phase_full} role rating (0-100)."]
        if grp:
            parts.append(f"Position Group: {grp['display_id']} · {grp['name']}.")
        pos_list = r.get("positions") or []
        if pos_list:
            parts.append(f"Natural Positions: {', '.join(str(p) for p in pos_list)}.")
        cols.append(
            ColDef(
                key=f"role:{rid}",
                cat="Role Ratings",
                server=f"role:{rid}",
                label=rid,
                num=True,
                def_w=104,
                min_w=70,
                modal_label=f"{rid} · {rname} ({phase})",
                role_id=rid,
                tip_title=f"{rid} · {rname} ({phase})",
                tip_body="\n".join(parts),
            )
        )
    return cols, {c.key: c for c in cols}


def col_tooltip_parts(col: ColDef, simplify_roles: bool = False) -> tuple[str, str]:
    """Return rich (title, body) explanation for any table column, position group, or role."""
    if col.role_id and simplify_roles:
        grp = STRICT_GROUP_BY_MEMBER.get(col.role_id)
        if grp:
            title = f"{grp['display_id']} · {grp['name']}"
            body = (
                f"FM27 Positional {grp['name']} rating (0-100).\n"
                f"Shared across: {', '.join(grp['members'])}."
            )
            return title, body
    title = col.tip_title or col.display_modal_label
    body = col.tip_body or "Click header to sort · Ctrl+Click for multi-sort · Right-click for column actions."
    return title, body


_TOOLTIP_LIGHT_MODE: bool = False


def set_tooltip_theme(is_light: bool) -> None:
    global _TOOLTIP_LIGHT_MODE
    _TOOLTIP_LIGHT_MODE = bool(is_light)


def format_tooltip_html(
    title: str,
    body: str,
    *,
    extra_hint: str = "",
    title_color: str = "#60a5fa",
) -> str:
    """Format a compact, snug-fitting, high-contrast DPI-aware tooltip card (zero bloated empty padding)."""
    import html as _html
    import textwrap as _tw

    is_light = _TOOLTIP_LIGHT_MODE
    eff_title_color = "#1d64d8" if (is_light and title_color.lower() == "#60a5fa") else title_color
    hint_color = "#475569" if is_light else "#94a3b8"

    t = _html.escape(str(title or ""))
    wrapped_lines: list[str] = []
    for raw_line in str(body or "").splitlines():
        s = raw_line.rstrip()
        if not s:
            wrapped_lines.append("")
        elif len(s) > 54 and not s.startswith("•"):
            wrapped_lines.extend(_tw.wrap(s, width=54, break_long_words=False, break_on_hyphens=False))
        else:
            wrapped_lines.append(s)
    b = "<br>".join(_html.escape(ln) for ln in wrapped_lines)

    parts = []
    if t:
        parts.append(
            f"<span style='font-weight:700; font-size:11.5pt; color:{eff_title_color};'>{t}</span>"
        )
    if b:
        # Omit hardcoded color on body so QToolTip's QSS text_strong color adapts automatically in both dark & light themes
        parts.append(
            f"<span style='font-size:10.5pt;'>{b}</span>"
        )
    if extra_hint:
        hint_lines = _tw.wrap(str(extra_hint), width=56, break_long_words=False, break_on_hyphens=False)
        h_html = "<br>".join(_html.escape(ln) for ln in hint_lines)
        parts.append(
            f"<span style='font-size:9.5pt; color:{hint_color};'>{h_html}</span>"
        )
    return "<qt style='white-space:nowrap;'>" + "<br>".join(parts) + "</qt>"


def format_loan_tooltip_html(player_name: str, parent_club: str, pal: dict[str, Any] | None = None) -> str:
    """Format the instant hover overlay card shown when hovering a player's Loan indicator."""
    is_light = (
        str(pal.get("key") or "").lower() == "daylight"
        if isinstance(pal, dict) and pal.get("key")
        else _TOOLTIP_LIGHT_MODE
    )
    tip_col = "#0369a1" if is_light else "#38bdf8"
    pname = str(player_name or "").strip()
    lp = str(parent_club or "").strip()
    ttl = f"{pname} — On Loan" if pname else "On Loan"
    body = f"On loan from {lp}" if lp else "Currently playing on loan"
    return format_tooltip_html(ttl, body, title_color=tip_col)


def is_col_hidden_by_privacy(key: str, privacy: dict[str, Any] | None) -> bool:
    p = privacy if isinstance(privacy, dict) else {}
    if key == "ca":
        return bool(p.get("hide_ca"))
    if key == "pa":
        return bool(p.get("hide_pa"))
    if key == "gap":
        return bool(p.get("hide_gap"))
    if key in ("dev_pct", "ga_dev_pct"):
        return bool(p.get("hide_dev_pct"))
    if key == "proj_ca":
        return bool(p.get("hide_proj_ca"))
    if key in REP_KEYS:
        return bool(p.get("hide_reputation"))
    hidden_attrs = p.get("hide_hidden_attrs") or ()
    if key in hidden_attrs:
        return True
    if key.startswith("attr:"):
        hk = HIDDEN_NAME_TO_KEY.get(key[5:])
        if hk and hk in hidden_attrs:
            return True
    return False


_MASKED_ATTR_COLS = frozenset({
    "pace", "acc", "sta", "jmp", "det", "work_rate", "nat_fit", "cons", "imp_m", "pres",
    "left_foot", "right_foot",
})
_MASKED_RATING_COLS = frozenset({
    "best_ip", "best_ip_score", "best_oop", "best_oop_score",
    "pure_ip", "pure_ip_score", "pure_oop", "pure_oop_score",
    "role", "target_score",
})


def is_col_masked_by_privacy(key: str, privacy: dict[str, Any] | None, scope: str = "all") -> bool:
    p = privacy if isinstance(privacy, dict) else {}
    mode = str(p.get("attribute_masking_mode") or "off").strip().lower()
    if mode == "off":
        return False
    allow_own = bool(p.get("mask_allow_own_club", True))
    if scope == "my_club" and allow_own:
        return False
    if key.startswith("attr:") or key in _MASKED_ATTR_COLS:
        return True
    if bool(p.get("mask_hide_unscouted_ratings", False)) and (key.startswith("role:") or key in _MASKED_RATING_COLS):
        return True
    return False


def col_header_label(col: ColDef, currency: str, simplify_roles: bool) -> str:
    sym = core_analyze.currency_symbol(currency).strip()
    if col.key == "wage_yr":
        return f"Wage {sym}/yr"
    if col.key == "wage_mo":
        return f"Wage {sym}/mo"
    if col.key == "wage_wk":
        return f"Wage {sym}/wk"
    if col.key == "value":
        return f"Value {sym}"
    if col.key == "release_clause":
        return f"Rel. Clause {sym}"
    if col.role_id and simplify_roles:
        grp = STRICT_GROUP_BY_MEMBER.get(col.role_id)
        if grp:
            return str(grp["display_id"])
    return col.label


import re as _re

_CURRENCY_STRIP_TOKENS: tuple[str, ...] = tuple(
    sorted(
        {
            *(sym.strip() for sym, _, _ in core_analyze.CURRENCIES.values() if sym.strip()),
            *(code.strip() for code in core_analyze.CURRENCIES.keys() if code.strip()),
            "€", "£", "$", "₺", "¥", "₩", "₹", "₽", "₫", "₱", "฿", "₪", "₦",
        },
        key=len,
        reverse=True,
    )
)
_CURRENCY_SYM_NONALPHA: tuple[str, ...] = tuple(
    tok for tok in _CURRENCY_STRIP_TOKENS if not tok.isalpha()
)
_CURRENCY_SYM_ALPHA: tuple[str, ...] = tuple(
    tok for tok in _CURRENCY_STRIP_TOKENS if tok.isalpha()
)
_CURRENCY_ALT_PAT = "|".join(_re.escape(tok) for tok in _CURRENCY_STRIP_TOKENS)
_CURRENCY_PREFIX_RE = _re.compile(rf"^(?:{_CURRENCY_ALT_PAT})(?=\s|$|[\d.,+-])", _re.IGNORECASE)
_CURRENCY_SUFFIX_PARTS: list[str] = []
if _CURRENCY_SYM_NONALPHA:
    _na_pat = "|".join(_re.escape(tok) for tok in _CURRENCY_SYM_NONALPHA)
    _CURRENCY_SUFFIX_PARTS.append(rf"(?:^|\s|(?<=[\d.,kmb]))(?:{_na_pat})$")
if _CURRENCY_SYM_ALPHA:
    _a2 = [tok for tok in _CURRENCY_SYM_ALPHA if len(tok) >= 2]
    _a1 = [tok for tok in _CURRENCY_SYM_ALPHA if len(tok) == 1]
    if _a2:
        _a2_pat = "|".join(_re.escape(tok) for tok in _a2)
        _CURRENCY_SUFFIX_PARTS.append(rf"(?:^|\s|(?<=[\d.,])|(?<=\d[kmb]))(?:{_a2_pat})$")
    if _a1:
        _a1_pat = "|".join(_re.escape(tok) for tok in _a1)
        _CURRENCY_SUFFIX_PARTS.append(rf"(?:^|\s|(?<=[\d.,]))(?:{_a1_pat})$")
_CURRENCY_SUFFIX_RE = _re.compile("|".join(_CURRENCY_SUFFIX_PARTS), _re.IGNORECASE)


def _normalize_money_number_str(s: str) -> str:
    """Normalize decimal vs thousands separators ('1,5' -> '1.5', '1,500,000' -> '1500000', '1.500,50' -> '1500.50')."""
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            return s.replace(".", "").replace(",", ".")
        return s.replace(",", "")
    if "," in s:
        parts = s.split(",")
        p0 = parts[0].lstrip("+-")
        if (
            len(parts) >= 2
            and p0.isascii()
            and p0.isdigit()
            and p0 != "0"
            and 1 <= len(p0) <= 3
            and all(len(p) == 3 and p.isascii() and p.isdigit() for p in parts[1:])
        ):
            return "".join(parts)
        return s.replace(",", ".")
    if s.count(".") > 1:
        parts = s.split(".")
        p0 = parts[0].lstrip("+-")
        if (
            p0.isascii()
            and p0.isdigit()
            and p0 != "0"
            and 1 <= len(p0) <= 3
            and all(len(p) == 3 and p.isascii() and p.isdigit() for p in parts[1:])
        ):
            return "".join(parts)
    return s


def parse_money_bound(raw: str, currency: str, eur_rate: float) -> float | None:
    s = str(raw or "").strip()
    if not s:
        return None
    # Strip active currency symbol/code or any known symbol/ISO code ONLY at prefix/suffix boundaries
    cur_sym = core_analyze.currency_symbol(currency).strip()
    cur_code = str(currency or "").strip()
    for _ in range(3):
        prev = s
        if cur_sym and s.lower().startswith(cur_sym.lower()) and (
            not all(ch.isalpha() or ch.isspace() for ch in cur_sym)
            or len(s) == len(cur_sym)
            or not s[len(cur_sym)].isalpha()
        ):
            s = s[len(cur_sym):].strip()
        elif cur_code and len(cur_code) >= 2 and s.lower().startswith(cur_code.lower()) and (len(s) == len(cur_code) or not s[len(cur_code)].isalpha()):
            s = s[len(cur_code):].strip()
        else:
            s = _CURRENCY_PREFIX_RE.sub("", s).strip()
        if cur_sym and s.lower().endswith(cur_sym.lower()) and (
            not all(ch.isalpha() or ch.isspace() for ch in cur_sym)
            or len(s) == len(cur_sym)
            or not s[len(s) - len(cur_sym) - 1].isalpha()
        ):
            s = s[: len(s) - len(cur_sym)].strip()
        elif cur_code and len(cur_code) >= 2 and s.lower().endswith(cur_code.lower()) and (len(s) == len(cur_code) or not s[len(s) - len(cur_code) - 1].isalpha()):
            s = s[: len(s) - len(cur_code)].strip()
        else:
            s = _CURRENCY_SUFFIX_RE.sub("", s).strip()
        if s == prev:
            break
    if not s:
        return None
    mult = 1.0
    low = s.lower()
    if low.endswith("b"):
        mult = 1_000_000_000.0
        s = s[:-1].strip()
    elif low.endswith("m"):
        mult = 1_000_000.0
        s = s[:-1].strip()
    elif low.endswith("k"):
        mult = 1_000.0
        s = s[:-1].strip()
    s = _normalize_money_number_str(s.replace(" ", "").replace("\u00a0", ""))
    if not s:
        return None
    try:
        val = float(s) * mult
    except ValueError:
        return None
    if not math.isfinite(val) or val < 0.0:
        return None
    rate = core_analyze.currency_rate(currency, eur_rate)
    return val / rate if rate > 0 else val


NATION_KEY_NAMES: dict[str, str] = {
    "AD": "Andorra", "AE": "United Arab Emirates", "AF": "Afghanistan", "AG": "Antigua & Barbuda",
    "AI": "Anguilla", "AL": "Albania", "AM": "Armenia", "AO": "Angola", "AR": "Argentina",
    "AS": "American Samoa", "AT": "Austria", "AU": "Australia", "AW": "Aruba", "AZ": "Azerbaijan",
    "BA": "Bosnia & Herzegovina", "BB": "Barbados", "BD": "Bangladesh", "BE": "Belgium",
    "BF": "Burkina Faso", "BG": "Bulgaria", "BH": "Bahrain", "BI": "Burundi", "BJ": "Benin",
    "BM": "Bermuda", "BN": "Brunei", "BO": "Bolivia", "BQ": "Bonaire", "BR": "Brazil",
    "BS": "Bahamas", "BT": "Bhutan", "BW": "Botswana", "BY": "Belarus", "BZ": "Belize",
    "CA": "Canada", "CD": "DR Congo", "CF": "Central African Republic", "CG": "Congo",
    "CH": "Switzerland", "CI": "Ivory Coast", "CK": "Cook Islands", "CL": "Chile", "CM": "Cameroon",
    "CN": "China", "CO": "Colombia", "CR": "Costa Rica", "CU": "Cuba", "CV": "Cape Verde",
    "CW": "Curaçao", "CY": "Cyprus", "CZ": "Czechia", "DE": "Germany", "DJ": "Djibouti",
    "DK": "Denmark", "DM": "Dominica", "DO": "Dominican Republic", "DZ": "Algeria", "EC": "Ecuador",
    "EE": "Estonia", "EG": "Egypt", "ER": "Eritrea", "ES": "Spain", "ES-PV": "Basque Country",
    "ET": "Ethiopia", "FI": "Finland", "FJ": "Fiji", "FO": "Faroe Islands", "FR": "France",
    "GA": "Gabon", "GB": "Northern Ireland / UK", "GB-ENG": "England", "GB-SCT": "Scotland",
    "GB-WLS": "Wales", "GD": "Grenada", "GE": "Georgia", "GF": "French Guiana", "GH": "Ghana",
    "GI": "Gibraltar", "GM": "Gambia", "GN": "Guinea", "GP": "Guadeloupe", "GQ": "Equatorial Guinea",
    "GR": "Greece", "GT": "Guatemala", "GU": "Guam", "GW": "Guinea-Bissau", "GY": "Guyana",
    "HK": "Hong Kong", "HN": "Honduras", "HR": "Croatia", "HT": "Haiti", "HU": "Hungary",
    "ID": "Indonesia", "IE": "Ireland", "IL": "Israel", "IN": "India", "IQ": "Iraq", "IR": "Iran",
    "IS": "Iceland", "IT": "Italy", "JM": "Jamaica", "JO": "Jordan", "JP": "Japan", "KE": "Kenya",
    "KG": "Kyrgyzstan", "KH": "Cambodia", "KM": "Comoros", "KN": "St. Kitts & Nevis",
    "KP": "North Korea", "KR": "South Korea", "KW": "Kuwait", "KY": "Cayman Islands",
    "KZ": "Kazakhstan", "LA": "Laos", "LB": "Lebanon", "LC": "St. Lucia", "LI": "Liechtenstein",
    "LK": "Sri Lanka", "LR": "Liberia", "LS": "Lesotho", "LT": "Lithuania", "LU": "Luxembourg",
    "LV": "Latvia", "LY": "Libya", "MA": "Morocco", "MC": "Monaco", "MD": "Moldova",
    "ME": "Montenegro", "MF": "Saint Martin", "MG": "Madagascar", "MK": "North Macedonia",
    "ML": "Mali", "MM": "Myanmar", "MN": "Mongolia", "MO": "Macau", "MP": "Northern Mariana Islands",
    "MQ": "Martinique", "MR": "Mauritania", "MS": "Montserrat", "MT": "Malta", "MU": "Mauritius",
    "MV": "Maldives", "MW": "Malawi", "MX": "Mexico", "MY": "Malaysia", "MZ": "Mozambique",
    "NA": "Namibia", "NC": "New Caledonia", "NE": "Niger", "NG": "Nigeria", "NI": "Nicaragua", "NL": "Netherlands",
    "NO": "Norway", "NP": "Nepal", "NZ": "New Zealand", "OM": "Oman", "PA": "Panama", "PE": "Peru",
    "PF": "Tahiti", "PG": "Papua New Guinea", "PH": "Philippines", "PK": "Pakistan", "PL": "Poland",
    "PR": "Puerto Rico", "PS": "Palestine", "PT": "Portugal", "PY": "Paraguay", "QA": "Qatar",
    "RE": "Réunion", "RO": "Romania", "RS": "Serbia", "RU": "Russia", "RW": "Rwanda", "SA": "Saudi Arabia",
    "SB": "Solomon Islands", "SC": "Seychelles", "SD": "Sudan", "SE": "Sweden", "SG": "Singapore",
    "SI": "Slovenia", "SK": "Slovakia", "SL": "Sierra Leone", "SM": "San Marino", "SN": "Senegal",
    "SO": "Somalia", "SR": "Suriname", "SS": "South Sudan", "ST": "São Tomé & Príncipe",
    "SV": "El Salvador", "SX": "Sint Maarten", "SY": "Syria", "SZ": "Eswatini",
    "TC": "Turks & Caicos", "TD": "Chad", "TG": "Togo", "TH": "Thailand", "TJ": "Tajikistan",
    "TL": "Timor-Leste", "TM": "Turkmenistan", "TN": "Tunisia", "TO": "Tonga", "TR": "Turkey",
    "TT": "Trinidad & Tobago", "TV": "Tuvalu", "TW": "Chinese Taipei", "TZ": "Tanzania",
    "TZ-ZN": "Zanzibar", "UA": "Ukraine", "UG": "Uganda", "US": "United States", "UY": "Uruguay",
    "UZ": "Uzbekistan", "VC": "St. Vincent & Grenadines", "VE": "Venezuela",
    "VG": "British Virgin Islands", "VI": "US Virgin Islands", "VN": "Vietnam", "VU": "Vanuatu",
    "WS": "Samoa", "XK": "Kosovo", "YE": "Yemen", "YT": "Mayotte", "ZA": "South Africa", "ZM": "Zambia",
    "ZW": "Zimbabwe",
}


def nation_display_name(key: str) -> str:
    return NATION_KEY_NAMES.get(str(key or "").upper(), str(key or ""))


def format_height(cm_val: Any, height_unit: str = "cm") -> str:
    """Format height in cm ('192 cm') or feet & inches (6'4\")."""
    if isinstance(cm_val, bool):
        return "—"
    try:
        fv = float(cm_val)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(fv):
        return "—"
    cm = int(round(fv))
    if cm <= 0:
        return "—"
    if str(height_unit or "cm").lower() == "ft":
        total_in = int(round(cm / 2.54))
        feet, inches = divmod(total_in, 12)
        return f"{feet}'{inches}\""
    return f"{cm} cm"


def parse_height_bound(raw: str, height_unit: str = "cm") -> float | None:
    """Parse height filter input in cm (e.g. '185'), meters ('1.85m'), or feet/inches (e.g. 6'2\", 6'2, 6.2, 6ft2) -> cm."""
    s = (
        str(raw or "")
        .strip()
        .lower()
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u2032", "'")
        .replace("\u201d", '"')
        .replace("\u201c", '"')
        .replace("\u2033", '"')
    )
    if not s:
        return None
    # Explicit meters suffix (e.g. '1.85m' or '1,85 m')
    m_meters = _re.match(r"^([0-9]+(?:[.,][0-9]+)?)\s*m$", s)
    if m_meters:
        try:
            mv = float(m_meters.group(1).replace(",", "."))
            if math.isfinite(mv) and 0.0 <= mv < 4.0:
                return round(mv * 100.0, 1)
        except ValueError:
            return None
        return None
    s = s.replace("cm", "").strip()
    if not s:
        return None
    m = _re.match(r"^([0-9]+)\s*(?:'|ft)\s*([0-9]{1,2})?\s*(?:\"|in)?$", s)
    if m:
        ft = int(m.group(1))
        inch = int(m.group(2) or 0)
        if inch >= 12:
            return None
        return round((ft * 12 + inch) * 2.54, 1)
    s_num = s.replace(",", ".")
    try:
        num = float(s_num)
    except ValueError:
        return None
    if not math.isfinite(num) or num < 0.0:
        return None
    if str(height_unit or "cm").lower() == "ft" and num < 10.0:
        # e.g. 6.2 -> 6'2", 6.10 -> 6'10", 6 -> 6'0"; reject >2 fractional digits as decimal feet
        if "." in s_num:
            parts = s_num.split(".", 1)
            if parts[0].isascii() and parts[0].isdigit() and parts[1].isascii() and parts[1].isdigit() and len(parts[1]) in (1, 2):
                ft = int(parts[0])
                inch = int(parts[1])
                if inch < 12:
                    return round((ft * 12 + inch) * 2.54, 1)
        return round(num * 30.48, 1)
    return num


_QF_MONEY_KEYS = frozenset({"value", "wage_yr", "wage_mo", "wage_wk", "release_clause"})

_QF_FIELD_MAP: dict[str, tuple[str, str, bool]] = {
    "age_min": ("age", "min", False), "age_max": ("age", "max", False),
    "ca_min": ("ca", "min", False), "ca_max": ("ca", "max", False),
    "pa_min": ("pa", "min", False), "pa_max": ("pa", "max", False),
    "gap_min": ("gap", "min", False), "gap_max": ("gap", "max", False),
    "dev_min": ("dev_pct", "min", False), "dev_max": ("dev_pct", "max", False),
    "proj_min": ("proj_ca", "min", False), "proj_max": ("proj_ca", "max", False),
    "height_min": ("height_cm", "min", False), "height_max": ("height_cm", "max", False),
    "val_min": ("value", "min", True), "val_max": ("value", "max", True),
    "wage_min": ("wage_yr", "min", True), "wage_max": ("wage_yr", "max", True),
    "rc_min": ("release_clause", "min", True), "rc_max": ("release_clause", "max", True),
    "det_min": ("det", "min", False), "det_max": ("det", "max", False),
    "wor_min": ("work_rate", "min", False), "wor_max": ("work_rate", "max", False),
    "pace_min": ("attr:Pace", "min", False), "pace_max": ("attr:Pace", "max", False),
    "acc_min": ("attr:Acceleration", "min", False), "acc_max": ("attr:Acceleration", "max", False),
    "prof_min": ("prof", "min", False), "prof_max": ("prof", "max", False),
    "amb_min": ("amb", "min", False), "amb_max": ("amb", "max", False),
    "pres_min": ("pres", "min", False), "pres_max": ("pres", "max", False),
    "cons_min": ("cons", "min", False), "cons_max": ("cons", "max", False),
    "impm_min": ("imp_m", "min", False), "impm_max": ("imp_m", "max", False),
    "inj_min": ("inj", "min", False), "inj_max": ("inj", "max", False),
}


def qf_fields_to_col_filters(
    qf_fields: dict[str, Any] | None,
    *,
    currency: str,
    eur_rate: float,
    height_unit: str = "cm",
    base_col_filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert Quick Filters numeric fields into canonical `col_filters` (shared by Players & Statistics tabs)."""
    import copy

    merged_filters: dict[str, Any] = copy.deepcopy(base_col_filters) if isinstance(base_col_filters, dict) else {}
    for ck, spec in merged_filters.items():
        if not isinstance(spec, dict):
            continue
        if ck in _QF_MONEY_KEYS or ck == "height_cm":
            is_money = ck in _QF_MONEY_KEYS
            for raw_k, bound_k in (("min_raw", "min"), ("max_raw", "max")):
                raw_s = str(spec.get(raw_k) or "").strip()
                if raw_s:
                    val = parse_money_bound(raw_s, currency, eur_rate) if is_money else parse_height_bound(raw_s, height_unit)
                    if val is not None:
                        spec[bound_k] = val
                    else:
                        spec.pop(bound_k, None)

    if not isinstance(qf_fields, dict):
        return merged_filters

    for fk, raw_val in qf_fields.items():
        if raw_val is None or isinstance(raw_val, bool):
            continue
        raw = str(raw_val).strip()
        if not raw:
            continue
        col_key = ""
        bound = ""
        is_money = False
        if fk in _QF_FIELD_MAP:
            col_key, bound, is_money = _QF_FIELD_MAP[fk]
        elif fk.startswith("attr:") and (fk.endswith(":min") or fk.endswith(":max")):
            bound = "min" if fk.endswith(":min") else "max"
            col_key = fk[:-4]
            if len(col_key) <= 5:
                continue
        elif fk.startswith("col:") and (fk.endswith(":min") or fk.endswith(":max")):
            bound = "min" if fk.endswith(":min") else "max"
            col_key = fk[4:-4]
            if not col_key:
                continue
        else:
            continue
        if is_money or col_key in _QF_MONEY_KEYS:
            val = parse_money_bound(raw, currency, eur_rate)
        elif col_key == "height_cm":
            val = parse_height_bound(raw, height_unit)
        else:
            s_num = raw.replace(" ", "").replace("\u00a0", "").replace("\u2212", "-")
            if s_num.endswith("%"):
                s_num = s_num[:-1].strip()
            if "," in s_num and "." not in s_num:
                parts = s_num.split(",")
                p0 = parts[0].lstrip("+-")
                if len(parts) >= 2 and p0.isascii() and p0.isdigit() and p0 != "0" and 1 <= len(p0) <= 3 and all(len(p) == 3 and p.isascii() and p.isdigit() for p in parts[1:]):
                    s_num = "".join(parts)
                else:
                    s_num = s_num.replace(",", ".")
            elif "," in s_num and "." in s_num:
                if s_num.rfind(",") > s_num.rfind("."):
                    s_num = s_num.replace(".", "").replace(",", ".")
                else:
                    s_num = s_num.replace(",", "")
            elif s_num.count(".") > 1:
                parts = s_num.split(".")
                p0 = parts[0].lstrip("+-")
                if p0.isascii() and p0.isdigit() and p0 != "0" and 1 <= len(p0) <= 3 and all(len(p) == 3 and p.isascii() and p.isdigit() for p in parts[1:]):
                    s_num = "".join(parts)
            try:
                fv = float(s_num)
                val = fv if math.isfinite(fv) else None
            except ValueError:
                val = None
        if val is not None:
            entry = merged_filters.get(col_key)
            if not isinstance(entry, dict):
                entry = {}
                merged_filters[col_key] = entry
            entry[bound] = val
            entry.pop(f"{bound}_raw", None)
    # Normalize inverted (min > max) ranges consistently across all filter tabs
    for spec in merged_filters.values():
        if isinstance(spec, dict) and "min" in spec and "max" in spec:
            lo_v, hi_v = spec["min"], spec["max"]
            if isinstance(lo_v, (int, float)) and isinstance(hi_v, (int, float)) and lo_v > hi_v:
                spec["min"], spec["max"] = hi_v, lo_v
    return merged_filters
