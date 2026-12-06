const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

const ALL_ATTR_NAMES = [
  "Pace","Acceleration","Stamina","Jumping Reach","Strength","Balance","Agility","Natural Fitness",
  "Anticipation","Concentration","Composure","Decisions","Work Rate","Off the Ball","Positioning","Vision","Flair","Leadership","Aggression","Bravery","Teamwork",
  "Dribbling","Finishing","First Touch","Passing","Technique","Crossing","Marking","Tackling","Heading","Long Shots","Corners","Free Kick Taking","Long Throws","Penalty Taking",
  "Reflexes","Handling","One vs One","Aerial Reach","Command of Area","Communication","Kicking","Throwing","Rushing Out (Tendency)","Punching","Eccentricity"
];

const ATTR_CAT = n => {
  if (["Pace","Acceleration","Stamina","Jumping Reach","Strength","Balance","Agility","Natural Fitness"].includes(n)) return "Physical";
  if (["Reflexes","Handling","One vs One","Aerial Reach","Command of Area","Communication","Kicking","Throwing","Rushing Out (Tendency)","Punching","Eccentricity"].includes(n)) return "Goalkeeping";
  if (["Dribbling","Finishing","First Touch","Passing","Technique","Crossing","Marking","Tackling","Heading","Long Shots","Corners","Free Kick Taking","Long Throws","Penalty Taking"].includes(n)) return "Technical";
  return "Mental";
};

const BASE_COLS = [
  { key:"name", cat:"Bio", server:"name", label:"Name", num:false, defW:210, minW:110,
    tipT:"Player Name", tipB:"Display name from save. Left-click row to open expanded profile; right-click row to copy name; click header to sort A-Z / Z-A." },
  { key:"uid", cat:"Bio", server:"uid", label:"UID", num:true, defW:96, minW:74,
    tipT:"Unique ID", tipB:"FM27 database Unique ID matching in-game Unique ID and F8/F9 export columns." },
  { key:"age", cat:"Bio", server:"age", label:"Age", num:true, defW:68, minW:54,
    tipT:"Age", tipB:"Player age at current save date." },
  { key:"birth_date", cat:"Bio", server:"birth_date", label:"DOB", num:false, defW:100, minW:84,
    tipT:"Date of Birth", tipB:"Player birth date stored in the save." },
  { key:"nation", cat:"Bio", server:"nation", label:"Nation", num:false, center:true, defW:88, minW:60,
    tipT:"Nationality", tipB:"Primary and secondary nationality flags. Hover a cell for 1s to read FIFA codes; type e.g. DE or TR below header to filter." },
  { key:"club", cat:"Bio", server:"club", label:"Club", num:false, defW:170, minW:90,
    tipT:"Club", tipB:"Current club holding the player's registration." },
  { key:"positions", cat:"Bio", server:"positions", label:"Pos", num:false, defW:120, minW:70,
    tipT:"Playable Positions", tipB:"Positions >= Min Natural Pos Rating (default 15 = Accomplished)." },
  { key:"height_cm", cat:"Bio", server:"height_cm", label:"Height", num:true, defW:78, minW:60,
    tipT:"Height (cm)", tipB:"Player height in centimeters." },
  { key:"left_foot", cat:"Bio", server:"left_foot", label:"L Foot", num:true, defW:68, minW:54,
    tipT:"Left Foot (1-20)", tipB:"Left foot proficiency (1-20)." },
  { key:"right_foot", cat:"Bio", server:"right_foot", label:"R Foot", num:true, defW:68, minW:54,
    tipT:"Right Foot (1-20)", tipB:"Right foot proficiency (1-20)." },
  { key:"skill_count", cat:"Bio", server:"skill_count", label:"SS", modalLabel:"Special Skills", num:true, defW:66, minW:52,
    tipT:"Special Skills (SS)", tipB:"Number of player special skills (preferred moves). Hover a cell to see all skills written out." },

  { key:"wage_yr", cat:"Money & Contract", server:"wage_yr", label:"Wage £/yr", num:true, money:true, defW:108, minW:84,
    tipT:"Yearly Wage", tipB:"Annualized contract salary (weekly save wage x 52), converted when EUR is selected (x1.1641). Filter supports K/M (e.g. 1.5M)." },
  { key:"wage_wk", cat:"Money & Contract", server:"wage_wk", label:"Wage £/wk", num:true, money:true, defW:106, minW:82,
    tipT:"Weekly Wage", tipB:"Weekly contract salary in selected currency. Filter supports K/M (e.g. 30K)." },
  { key:"value", cat:"Money & Contract", server:"value", label:"Value £", num:true, money:true, defW:104, minW:80,
    tipT:"Transfer Value", tipB:"Estimated player transfer value in selected currency. Filter supports K/M (e.g. 5M)." },
  { key:"contract_end", cat:"Money & Contract", server:"contract_end", label:"Expires", num:false, defW:102, minW:84,
    tipT:"Contract Expiry Date", tipB:"End date of the player's current contract." },
  { key:"squad_status", cat:"Money & Contract", server:"squad_status", label:"Agreed Time", num:false, defW:130, minW:85,
    tipT:"Agreed Playing Time", tipB:"Squad status agreed in current contract." },
  { key:"on_loan", cat:"Money & Contract", server:"on_loan", label:"Loan", num:false, center:true, defW:62, minW:50,
    tipT:"On Loan", tipB:"Shows 'Yes' if player is currently out/in on loan." },

  { key:"caps", cat:"Match Stats", server:"caps", label:"Caps", num:true, defW:68, minW:54,
    tipT:"International Caps (Save Stats)", tipB:"International appearances recorded in save's player_season_stats (0 at pre-season start 2026-07-06 until matches are played)." },
  { key:"apps", cat:"Match Stats", server:"apps", label:"Apps", num:true, defW:68, minW:54,
    tipT:"Season Appearances (Save Stats)", tipB:"Current-season club appearances (starts + subs) from player_season_stats (0 at pre-season start until matches are played)." },
  { key:"goals", cat:"Match Stats", server:"goals", label:"Goals", num:true, defW:68, minW:54,
    tipT:"Season Goals", tipB:"Goals recorded in current-season stats." },
  { key:"assists", cat:"Match Stats", server:"assists", label:"Ast", num:true, defW:66, minW:52,
    tipT:"Season Assists", tipB:"Assists recorded in current-season stats." },
  { key:"avg_rating", cat:"Match Stats", server:"avg_rating", label:"AvgR", num:true, defW:70, minW:54,
    tipT:"Season Average Rating", tipB:"Current-season match average rating." },

  { key:"ca", cat:"Hidden & Dev", server:"ca", label:"CA", num:true, defW:68, minW:54,
    tipT:"Current Ability (Hidden, 1-200)", tipB:"Hidden Current Ability read directly from the .fm save via fmsave." },
  { key:"pa", cat:"Hidden & Dev", server:"pa", label:"PA", num:true, defW:68, minW:54,
    tipT:"Potential Ability (Hidden, 1-200)", tipB:"Hidden Potential Ability ceiling read directly from the .fm save via fmsave." },
  { key:"gap", cat:"Hidden & Dev", server:"gap", label:"Gap", num:true, defW:68, minW:54,
    tipT:"Remaining Headroom (PA - CA)", tipB:"Points left between Current Ability and Potential Ability." },
  { key:"dev_pct", cat:"Hidden & Dev", server:"dev_pct", label:"Dev%", num:true, defW:74, minW:58,
    tipT:"Development Probability (0-100%)", tipB:"Empirical (Default): gap-independent rate using Professionalism (<7 floor, 2× weight), Ambition, Determination, Natural Fitness, Age & GK +2.5yr shift (excludes Work Rate & Injury Proneness; off by default for gap scaling). Legacy mode available in Formula & Settings." },
  { key:"ga_dev_pct", cat:"Hidden & Dev", server:"ga_dev_pct", label:"GADev%", num:true, defW:78, minW:60,
    tipT:"Gap-Aware Dev% (0-100%)", tipB:"Always gap-aware development probability: scales odds by remaining (PA - CA) headroom using active Dev Calc Mode (never factors in Injury Proneness in Empirical mode)." },
  { key:"proj_ca", cat:"Hidden & Dev", server:"proj_ca", label:"Proj CA", num:true, defW:76, minW:58,
    tipT:"Projected CA", tipB:"Expected realized CA under active Dev Calc Mode (capped at PA; Empirical uses truncated capacity expectation, Legacy uses CA + Gap × Dev%/100)." },
  { key:"det", cat:"Hidden & Dev", server:"det", label:"Det", num:true, defW:64, minW:52,
    tipT:"Determination (1-20)", tipB:"Secondary CA development driver (~0.5× Professionalism) and tiny pitch check modifier (+5.85% ver4, flat >16)." },
  { key:"work_rate", cat:"Hidden & Dev", server:"work_rate", label:"Wor", num:true, defW:64, minW:52,
    tipT:"Work Rate (1-20)", tipB:"FM27 ver4 / Study 12 strict floor stat: 1->4 captures ~81% of value, flat 9-20 (zero bonus above 12; zero CA dev weight in Empirical mode)." },
  { key:"inj", cat:"Hidden & Dev", server:"inj", label:"InjPr", num:true, defW:66, minW:52,
    tipT:"Injury Proneness (Hidden, 1-20)", tipB:"Lower is better (<=6 durable, >=14 fragile). Shown for scouting only — excluded from Empirical Dev%." },
  { key:"prof", cat:"Hidden & Dev", server:"prof", label:"Prof", num:true, defW:64, minW:52,
    tipT:"Professionalism (Hidden, 1-20)", tipB:"Strongest hidden CA growth driver (~2× Det/Amb, severe floor <7) plus direct match-engine low-end floor <10 (Study 27: 1 = -0.41 ppg)." },
  { key:"amb", cat:"Hidden & Dev", server:"amb", label:"Amb", num:true, defW:64, minW:52,
    tipT:"Ambition (Hidden, 1-20)", tipB:"Hidden personality drive to maximize potential; active in Dev% alongside Professionalism." },
  { key:"pres", cat:"Hidden & Dev", server:"pres", label:"Pres", num:true, defW:64, minW:52,
    tipT:"Pressure (Hidden, 1-20)", tipB:"FM27 #1 hidden match stat (Study 27: 1 = -0.68 real ppg; ver4: +20.5% Home, >54% in 1->4, flat >14 for non-attackers)." },
  { key:"cons", cat:"Hidden & Dev", server:"cons", label:"Cons", num:true, defW:64, minW:52,
    tipT:"Consistency (Hidden, 1-20)", tipB:"Season-long match rating driver (+0.02 avg rating/pt in Olson study; ver4 Home +8.4%; rises +1/yr from age 23+)." },
  { key:"imp_m", cat:"Hidden & Dev", server:"imp_m", label:"ImpM", num:true, defW:66, minW:52,
    tipT:"Important Matches (Hidden, 1-20)", tipB:"Situational big-game modifier (+2.98% Home n.s. outfield; minor +8 weight on GK). Tie-breaker in Empirical mode." },
  { key:"loyalty", cat:"Hidden & Dev", server:"loyalty", label:"Loy", num:true, defW:64, minW:52, tipT:"Loyalty (Hidden, 1-20)", tipB:"Likelihood to stay at club / reject rivals." },
  { key:"adaptability", cat:"Hidden & Dev", server:"adaptability", label:"Adap", num:true, defW:64, minW:52, tipT:"Adaptability (Hidden, 1-20)", tipB:"How fast player settles abroad." },
  { key:"sportsmanship", cat:"Hidden & Dev", server:"sportsmanship", label:"Sport", num:true, defW:64, minW:52, tipT:"Sportsmanship (Hidden, 1-20)", tipB:"Fair play behavior." },
  { key:"temperament", cat:"Hidden & Dev", server:"temperament", label:"Temp", num:true, defW:64, minW:52, tipT:"Temperament (Hidden, 1-20)", tipB:"Emotional control / disciplinary risk." },
  { key:"controversy", cat:"Hidden & Dev", server:"controversy", label:"Cont", num:true, defW:64, minW:52, tipT:"Controversy (Hidden, 1-20)", tipB:"Lower is calmer in media/locker room." },
  { key:"versatility", cat:"Hidden & Dev", server:"versatility", label:"Vers", num:true, defW:64, minW:52, tipT:"Versatility (Hidden, 1-20)", tipB:"Ease of learning new positions." },
  { key:"dirtiness", cat:"Hidden & Dev", server:"dirtiness", label:"Dirt", num:true, defW:64, minW:52, tipT:"Dirtiness (Hidden, 1-20)", tipB:"Tendency to commit cynical fouls / cards." },

  { key:"rep_current", cat:"Reputation", server:"rep_current", label:"Curr Rep", modalLabel:"Current Reputation", num:true, defW:84, minW:64,
    tipT:"Current Reputation (1-10,000)", tipB:"Player's current overall reputation in FM27 (1-10,000). Primary reputation figure used to rank player stature." },
  { key:"rep_home", cat:"Reputation", server:"rep_home", label:"Home Rep", modalLabel:"Home Reputation", num:true, defW:84, minW:64,
    tipT:"Home Reputation (1-10,000)", tipB:"Player's domestic reputation within their home nation/league in FM27 (1-10,000)." },
  { key:"rep_world", cat:"Reputation", server:"rep_world", label:"World Rep", modalLabel:"World Reputation", num:true, defW:86, minW:66,
    tipT:"World Reputation (1-10,000)", tipB:"Player's international / worldwide reputation in FM27 (1-10,000)." },
  { key:"club_reputation", cat:"Reputation", server:"club_reputation", label:"Club Rep", modalLabel:"Club Reputation", num:true, defW:84, minW:64,
    tipT:"Club Reputation (1-10,000)", tipB:"Reputation of the player's current registered club (1-10,000), or blank for free agents." },
  { key:"rep_bucket", cat:"Reputation", server:"rep_bucket", label:"Rep Bkt", modalLabel:"Reputation Bucket", num:true, defW:78, minW:60,
    tipT:"Reputation Bucket (0-200)", tipB:"Coarse reputation bucket stored in the save header (0-200, unconfirmed/lossy). Use Current Reputation for exact ranking." },

  { key:"best_ip_score", cat:"DWRS Roles", server:"best_ip", label:"Best IP", num:true, defW:118, minW:86,
    tipT:"Best Natural In-Possession Role (0-100)", tipB:"Highest DWRS FM27 score among natural/accomplished In-Possession roles." },
  { key:"best_oop_score", cat:"DWRS Roles", server:"best_oop", label:"Best OOP", num:true, defW:120, minW:86,
    tipT:"Best Natural Out-of-Possession Role (0-100)", tipB:"Highest DWRS FM27 score among natural/accomplished Out-of-Possession roles." },
  { key:"pure_ip_score", cat:"DWRS Roles", server:"pure_ip", label:"Pure IP", num:true, defW:116, minW:86,
    tipT:"Pure Rating Best IP (Retraining)", tipB:"Best IP role ignoring position familiarity (outfield-only for outfielders; GK-only for GKs)." },
  { key:"pure_oop_score", cat:"DWRS Roles", server:"pure_oop", label:"Pure OOP", num:true, defW:118, minW:86,
    tipT:"Pure Rating Best OOP (Retraining)", tipB:"Best OOP role ignoring position familiarity (outfield-only for outfielders; GK-only for GKs)." },
];

const SHORT_LABEL = {
  "Acceleration":"Acc","Jumping Reach":"Jmp","Natural Fitness":"NatFit","Work Rate":"Wor",
  "Off the Ball":"OTB","Positioning":"PosAt","First Touch":"1stT","Free Kick Taking":"FK",
  "Long Shots":"LngSh","Long Throws":"LngTh","Penalty Taking":"Pen","One vs One":"1v1",
  "Aerial Reach":"Aer","Command of Area":"Cmd","Communication":"Comm","Rushing Out (Tendency)":"Rush"
};

const STATIC_COLS = [
  ...BASE_COLS,
  ...ALL_ATTR_NAMES.map(name => ({
    key: "attr:" + name,
    attrName: name,
    cat: ATTR_CAT(name),
    server: "attr:" + name,
    label: SHORT_LABEL[name] || name,
    num: true,
    defW: 64,
    minW: 50,
    tipT: `${name} (1-20)`,
    tipB: `Visible ${ATTR_CAT(name).toLowerCase()} attribute read from the save. Click header to sort highest/lowest.`
  }))
];

let ALL_COLS = STATIC_COLS.slice();
let COL_MAP = Object.fromEntries(ALL_COLS.map(c => [c.key, c]));

const PRESETS = {
  default: ["name","age","nation","wage_yr","value","height_cm","caps","apps","ca","pa","det","work_rate","inj","prof"],
  scouting: ["name","age","nation","club","positions","ca","pa","gap","dev_pct","proj_ca","best_ip_score","best_oop_score","pure_ip_score","prof","amb","pres","cons","imp_m","inj","attr:Pace","attr:Acceleration","value"],
  wonderkid: ["name","age","nation","club","positions","ca","pa","gap","dev_pct","proj_ca","prof","amb","pres","det","inj","best_ip_score","pure_ip_score","value"],
  compact: ["name","age","nation","wage_yr","value","ca","pa","dev_pct","proj_ca","best_ip_score","prof","pres"],
};

const STORE_KEY = "fm27_ui_prefs_v5";
let PREFS = loadPrefs();
let viewReady = false;
let viewTimer = null;
let viewRevision = 0;
let lastViewJson = "";
let pendingView = null;
const viewClient = crypto.randomUUID();
let STATE = null;
let LAST_RESULT = { total_matched: 0, returned: 0, elapsed_ms: 0, rows: [] };
let ACTIVE_DRAWER_PLAYER = null;
let drawerVersion = 0;
let COL_FILTERS = {};
let ADV_FILTERS = {};
let ROLE_COLS = [];
let roleAnchorId = null;
let positionAnchorId = null;
let skillAnchorId = null;
let MODAL_SKILL_IDS = [];
let MODAL_SKILL_MODE = "all";
let sortKey = "ca";
let sortKeys = ["ca"];
let sortDir = "desc";
let sortDirs = {ca: "desc"};

function setSortState(keys, dir = sortDir, directions = {}) {
  const uniq = [];
  for (const k of (Array.isArray(keys) ? keys : [keys])) {
    if (typeof k === "string" && k && !uniq.includes(k)) uniq.push(k);
  }
  let next = uniq.length ? uniq : ["ca"];
  if (next.length > 1) {
    const nums = next.filter(k => COL_MAP[k]?.num);
    next = nums.length ? nums : [next[0]];
  }
  sortKeys = next;
  sortKey = next[0];
  sortDirs = Object.fromEntries(next.map(k => [k, (directions[k] ?? dir) === "asc" ? "asc" : "desc"]));
  sortDir = sortDirs[sortKey];
}
let suppressHeaderClick = false;
const FILTER_IDLE_MS = 120;
const PLAYER_FILTER_INPUTS = "#fSearch, #fClub, #theadFilters input[data-fkey]";
let filterQueryTimer = null;
let activeQueryCtrl = null;

const THEME_STORE_KEY = "fm27_ui_theme_v1";
const THEME_DEFAULT_ACCENTS = {
  midnight: "#58a6ff",
  oled: "#60a5fa",
  nordic: "#88c0d0",
  emerald: "#34d399",
  daylight: "#1d64d8",
};
const DEFAULT_AGE_FACTORS = {
  "15": 1.0, "16": 1.0, "17": 1.0, "18": 1.0, "19": 0.95, "20": 0.88,
  "21": 0.78, "22": 0.66, "23": 0.52, "24": 0.38, "25": 0.25,
  "26": 0.14, "27": 0.07, "28": 0.03,
};

function applyUiTheme(uiCfg, persistLocal = true) {
  const cfg = uiCfg && typeof uiCfg === "object" ? uiCfg : {};
  const theme = ["oled", "midnight", "nordic", "emerald", "daylight"].includes(cfg.theme) ? cfg.theme : "oled";
  const density = ["compact", "comfortable", "large"].includes(cfg.density) ? cfg.density : "comfortable";
  const accent = typeof cfg.accent === "string" && /^#[0-9a-fA-F]{6}$/.test(cfg.accent.trim()) ? cfg.accent.trim() : "";
  const hc = Boolean(cfg.high_contrast);

  const root = document.documentElement;
  root.dataset.theme = theme;
  root.dataset.density = density;
  if (hc) root.dataset.hc = "1";
  else delete root.dataset.hc;
  if (accent) root.style.setProperty("--accent", accent);
  else root.style.removeProperty("--accent");

  const tSel = document.getElementById("uiThemeSelect");
  const dSel = document.getElementById("uiDensitySelect");
  const aInp = document.getElementById("uiAccentPicker");
  const hChk = document.getElementById("uiHighContrast");
  if (tSel) tSel.value = theme;
  if (dSel) dSel.value = density;
  if (aInp) aInp.value = accent || THEME_DEFAULT_ACCENTS[theme] || "#60a5fa";
  if (hChk) hChk.checked = hc;

  if (persistLocal) {
    try { localStorage.setItem(THEME_STORE_KEY, JSON.stringify({ theme, density, accent, high_contrast: hc })); } catch (_) {}
  }
}

try {
  const cachedTheme = JSON.parse(localStorage.getItem(THEME_STORE_KEY) || "null");
  applyUiTheme(cachedTheme || { theme: "oled" }, false);
} catch (_) {
  applyUiTheme({ theme: "oled" }, false);
}

const measureCanvas = document.createElement("canvas");
const measureCtx = measureCanvas.getContext("2d");

function clampZoom(val) {
  const n = Math.round(Number(val));
  return Number.isFinite(n) && n > 0 ? Math.min(300, Math.max(25, n)) : 100;
}

function normalizeFitMode(val) {
  return (val === "fit" || val === "compact" || val === "auto") ? val : "fit";
}

function loadPrefs() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORE_KEY) || "{}");
    const vis = Array.isArray(raw.visible) ? raw.visible.filter(k => typeof k === "string" && (COL_MAP[k] || k.startsWith("role:"))) : [];
    return {
      visible: vis.length ? vis : (raw.visible?.length ? ["name"] : PRESETS.default.slice()),
      widths: raw.widths || {},
      fitMode: normalizeFitMode(raw.fitMode),
      freeze: raw.freeze !== false,
      zoom: clampZoom(raw.zoom ?? 100),
      currency: (typeof raw.currency === "string" && /^[A-Z]{3}$/.test(raw.currency.toUpperCase())) ? raw.currency.toUpperCase() : null,
      simplifyRoles: typeof raw.simplify_roles === "boolean" ? raw.simplify_roles : false,
    };
  } catch {
    return { visible: PRESETS.default.slice(), widths: {}, fitMode: "fit", freeze: true, zoom: 100, currency: null, simplifyRoles: false };
  }
}

function savePrefs(delay = 150) {
  if (!viewReady) return;
  const view = gatherView();
  const json = JSON.stringify(view);
  if (json === lastViewJson) return;
  lastViewJson = json;
  pendingView = { client: viewClient, revision: ++viewRevision, view };
  clearTimeout(viewTimer);
  viewTimer = setTimeout(() => flushView().catch(showSettingsError), delay);
}

function showSettingsError(err) {
  document.getElementById("statusLine").textContent = "Could not save settings: " + err.message;
}

async function flushView() {
  clearTimeout(viewTimer);
  const pending = pendingView;
  if (!pending) return;
  await api("/api/view", pending);
  if (pendingView === pending) pendingView = null;
}

let CURRENCY_CATALOG = [
  { code: "EUR", symbol: "€", name: "Euro", rate: 1.1641 },
  { code: "GBP", symbol: "£", name: "British Pound", rate: 1.0 },
  { code: "USD", symbol: "$", name: "US Dollar", rate: 1.27 },
];
let CURRENCY_MAP = Object.fromEntries(CURRENCY_CATALOG.map(c => [c.code, c]));

function syncCurrencyCatalog(list) {
  if (!Array.isArray(list) || !list.length) return;
  CURRENCY_CATALOG = list;
  CURRENCY_MAP = Object.fromEntries(list.map(c => [c.code, c]));
  const sel = document.getElementById("currencySelect");
  if (!sel) return;
  sel.innerHTML = list.map(c =>
    `<option value="${esc(c.code)}">${esc(c.symbol.trim())} ${esc(c.code)} · ${esc(c.name)}</option>`
  ).join("");
  sel.value = activeCurrency();
}

function activeCurrency() {
  const c = String(PREFS.currency || STATE?.config?.currency || "EUR").toUpperCase();
  return CURRENCY_MAP[c] ? c : "EUR";
}

function moneySymbol() {
  const cur = CURRENCY_MAP[activeCurrency()];
  return cur ? cur.symbol : "€";
}

function moneyRate() {
  const code = activeCurrency();
  if (code === "EUR") return Number(STATE?.config?.eur_per_gbp || 1.1641);
  const custom = STATE?.config?.currency_rates?.[code];
  if (custom && Number(custom) > 0) return Number(custom);
  return Number(CURRENCY_MAP[code]?.rate || 1.0);
}

function formatMoney(gbpVal) {
  if (gbpVal == null || Number(gbpVal) < 0) return "";
  const v = Math.round(Number(gbpVal) * moneyRate());
  const sym = moneySymbol();
  if (v <= 0) return sym + "0";
  if (v >= 1_000_000_000) return sym + (v / 1_000_000_000).toFixed(2) + "B";
  if (v >= 1_000_000) return sym + (v / 1_000_000).toFixed(2) + "M";
  if (v >= 1_000) return sym + (v < 10_000 ? (v / 1_000).toFixed(1) : Math.round(v / 1_000)) + "K";
  return sym + v;
}

function roleDisplayLabel(colOrId) {
  const id = typeof colOrId === "string" ? colOrId : colOrId?.roleId;
  if (id && isSimplifiedRoleMode()) {
    const g = STRICT_GROUP_BY_MEMBER[id];
    if (g) return g.displayId;
  }
  if (typeof colOrId === "string") return COL_MAP["role:" + colOrId]?.label || colOrId;
  return colOrId?.label || "";
}

function colLabel(col) {
  if (!col) return "";
  if (col.key === "wage_yr") return `Wage ${moneySymbol()}/yr`;
  if (col.key === "wage_wk") return `Wage ${moneySymbol()}/wk`;
  if (col.key === "value") return `Value ${moneySymbol()}`;
  if (col.roleId) return roleDisplayLabel(col);
  return col.label;
}

function colTipTitle(col) {
  if (!col) return "";
  if (col.roleId && isSimplifiedRoleMode()) {
    const g = STRICT_GROUP_BY_MEMBER[col.roleId];
    if (g) return `${g.displayId} · ${g.name}`;
  }
  return col.tipT;
}

function colTipBody(col) {
  if (!col) return "";
  if (col.roleId && isSimplifiedRoleMode()) {
    const g = STRICT_GROUP_BY_MEMBER[col.roleId];
    if (g) return `FM27 Positional ${g.name} rating (0-100). Shared across: ${g.members.join(", ")}.`;
  }
  return col.tipB;
}

function colModalLabel(col) {
  if (!col) return "";
  return col.modalLabel || colLabel(col);
}

function roleColLabel(r) {
  if (!r) return "";
  if (r.id.endsWith("-IP") || r.id.endsWith("-OOP")) return r.id;
  const ph = String(r.phase || "").toUpperCase();
  return ph ? `${r.id} (${ph})` : r.id;
}

function registerDynamicRoleCols(roles) {
  ROLE_COLS = (roles || []).map(r => {
    const lbl = roleColLabel(r);
    return {
      key: "role:" + r.id,
      roleId: r.id,
      phase: r.phase,
      cat: "Role Ratings",
      server: "role:" + r.id,
      label: lbl,
      num: true,
      defW: Math.max(78, lbl.length * 7 + 26),
      minW: 58,
      tipT: `${lbl} · ${r.name}`,
      tipB: `DWRS FM27 ${r.phase === "ip" ? "In-Possession" : "Out-of-Possession"} rating (0-100).`,
    };
  });
  ALL_COLS = [...STATIC_COLS, ...ROLE_COLS];
  COL_MAP = Object.fromEntries(ALL_COLS.map(c => [c.key, c]));
  const cleaned = PREFS.visible.filter(k => COL_MAP[k]);
  if (cleaned.length !== PREFS.visible.length) {
    PREFS.visible = cleaned.length ? cleaned : ["name"];
    savePrefs();
  }
}

function parseFilterNum(raw, isMoney) {
  let s = String(raw ?? "").trim().replace(/[€£$,\s]/g, "");
  if (!s) return null;
  let mult = 1.0;
  if (/[mM]$/.test(s)) { mult = 1_000_000; s = s.slice(0, -1); }
  else if (/[kK]$/.test(s)) { mult = 1_000; s = s.slice(0, -1); }
  const n = Number(s);
  if (!Number.isFinite(n)) return null;
  const val = n * mult;
  return isMoney ? (val / moneyRate()) : val;
}

function buildServerColFilters() {
  const out = {};
  for (const [key, spec] of Object.entries(COL_FILTERS)) {
    const col = COL_MAP[key];
    if (!col || !spec) continue;
    if ((key === "nation" || key === "positions") && Array.isArray(spec.codes) && spec.codes.length) {
      out[key] = { codes: spec.codes.slice() };
    } else if (col.num) {
      const fmin = parseFilterNum(spec.min, Boolean(col.money));
      const fmax = parseFilterNum(spec.max, Boolean(col.money));
      if (fmin !== null || fmax !== null) {
        out[key] = {};
        if (fmin !== null) out[key].min = fmin;
        if (fmax !== null) out[key].max = fmax;
      }
    } else {
      const txt = String(spec.text || "").trim();
      if (txt) out[key] = { text: txt };
    }
  }
  return out;
}

function countActiveAdvFilters() {
  let n = 0;
  if (ADV_FILTERS.gender_mode && ADV_FILTERS.gender_mode !== "exclude_women") n++;
  if (ADV_FILTERS.free_transfer) n++;
  if (ADV_FILTERS.contract_expiry) n++;
  if (ADV_FILTERS.loan_mode) n++;
  if (ADV_FILTERS.eu_mode) n++;
  if (ADV_FILTERS.hg_mode) n++;
  if (ADV_FILTERS.foot_mode) n++;
  if (Array.isArray(ADV_FILTERS.skill_ids) && ADV_FILTERS.skill_ids.length) n++;
  for (const [, key, side] of MODAL_CF_NUM_MAP) {
    if (String(COL_FILTERS[key]?.[side] ?? "").trim()) n++;
  }
  return n;
}

function hasAnyColFilter() {
  if (countActiveAdvFilters() > 0) return true;
  return Object.values(COL_FILTERS).some(spec =>
    spec && (
      String(spec.min ?? "").trim() ||
      String(spec.max ?? "").trim() ||
      (spec.text && spec.text.trim()) ||
      (Array.isArray(spec.codes) && spec.codes.length > 0)
    )
  );
}

function updateClearFilterBtn() {
  const btn = document.getElementById("btnClearFilters");
  if (btn) btn.style.display = hasAnyColFilter() ? "" : "none";
  const qBtn = document.getElementById("btnQuickFilters");
  const qCnt = document.getElementById("advFilterCount");
  const cnt = countActiveAdvFilters();
  if (qCnt) qCnt.textContent = String(cnt);
  if (qBtn) qBtn.classList.toggle("active", cnt > 0);
}

function clearColFilters() {
  COL_FILTERS = {};
  ADV_FILTERS = {};
  positionAnchorId = null;
  skillAnchorId = null;
  MODAL_SKILL_IDS = [];
  MODAL_SKILL_MODE = "all";
  closeSelectionPop();
  savePrefs();
  closeNationPop();
  const fRow = document.getElementById("theadFilters");
  if (fRow) fRow.dataset.sig = "";
  updateClearFilterBtn();
  renderTable();
  if (STATE?.save) runQuery();
}

const REGION_DN = (typeof Intl !== "undefined" && Intl.DisplayNames)
  ? new Intl.DisplayNames(["en"], { type: "region" })
  : null;
const NATION_NAME_OVERRIDE = {
  "GB-ENG": "England", "GB-SCT": "Scotland", "GB-WLS": "Wales",
  "GB": "Northern Ireland", "TR": "Turkey",
};
const NATION_ALIAS = {
  "TR": "turkey turkiye türkiye",
  "GB-ENG": "england uk great britain",
  "GB-SCT": "scotland uk",
  "GB-WLS": "wales cymru uk",
  "GB": "northern ireland uk ulster",
  "CZ": "czech republic czechia",
  "CI": "ivory coast cote d'ivoire",
  "NL": "holland netherlands",
  "US": "united states usa america",
  "KR": "south korea republic of korea",
  "KP": "north korea dprk",
  "CD": "dr congo democratic republic congo",
  "CG": "congo republic",
  "IE": "ireland republic of ireland eire",
  "AE": "uae united arab emirates",
  "BA": "bosnia herzegovina",
  "CV": "cape verde cabo verde",
  "MK": "macedonia north macedonia",
  "SZ": "swaziland eswatini",
  "PS": "palestine palestinian territories",
  "TL": "east timor timor-leste",
};
let NATION_CATALOG = [];

function foldText(s) {
  return String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function matchesSearch(text, query) {
  const q = foldText(query).trim().replace(/\s+/g, " ");
  if (!q) return true;
  const hay = foldText(text);
  if (hay.includes(q)) return true;
  if (hay.replace(/-/g, "").includes(q)) return true;
  if (hay.replace(/-/g, " ").replace(/\s+/g, " ").includes(q)) return true;
  return false;
}

function buildNationCatalog(rawNations) {
  const items = (rawNations || []).map(entry => {
    const key = entry.key;
    const fifa = entry.fifa || [];
    const disp = NATION_NAME_OVERRIDE[key]
      || ((REGION_DN && key.length === 2) ? REGION_DN.of(key) : key)
      || key;
    const search = foldText([disp, key, ...fifa, NATION_ALIAS[key] || ""].join(" "));
    return { key, name: disp, fifaText: fifa.join("/"), search };
  });
  items.sort((a, b) => a.name.localeCompare(b.name));
  return items;
}

function nationBtnHtml() {
  const codes = COL_FILTERS.nation?.codes || [];
  if (!codes.length) return `<span style="color:#5d697a">Countries...</span>`;
  if (codes.length === 1) {
    const k = codes[0];
    return `<span class="flag-strip"><img class="flag-ico" src="/flag/${encodeURIComponent(k)}.svg" alt="${esc(k)}"><span>${esc(k)}</span></span>`;
  }
  const icons = codes.slice(0, 2).map(k => `<img class="flag-ico" src="/flag/${encodeURIComponent(k)}.svg" alt="${esc(k)}">`).join("");
  return `<span class="flag-strip">${icons}<span>(${codes.length})</span></span>`;
}

function updateNationFilterBtn() {
  const btn = document.getElementById("nationFilterBtn");
  if (!btn) return;
  const active = Boolean(COL_FILTERS.nation?.codes?.length);
  btn.classList.toggle("active-f", active);
  btn.innerHTML = nationBtnHtml();
}

function closeNationPop() {
  const pop = document.getElementById("nationPop");
  if (pop) pop.style.display = "none";
}

function toggleNationPop(e) {
  e.stopPropagation();
  hideTip();
  closeColCtxMenu();
  const pop = document.getElementById("nationPop");
  const btn = document.getElementById("nationFilterBtn");
  if (!pop || !btn) return;
  if (pop.style.display === "block") {
    closeNationPop();
    return;
  }
  closeSelectionPop();
  closeSavePop();
  closeExportPop();
  const searchEl = document.getElementById("nationPopSearch");
  if (searchEl) searchEl.value = "";
  renderNationPopList();
  showAnchoredPop(pop, btn, searchEl);
}

function showAnchoredPop(pop, btn, searchEl) {
  pop.style.display = "block";
  const br = btn.getBoundingClientRect();
  const pr = pop.getBoundingClientRect();
  const left = Math.max(8, Math.min(br.left, window.innerWidth - pr.width - 8));
  const top = (br.bottom + pr.height + 8 <= window.innerHeight)
    ? br.bottom + 4
    : Math.max(8, br.top - pr.height - 4);
  pop.style.left = left + "px";
  pop.style.top = top + "px";
  if (searchEl) searchEl.focus();
}

function renderNationPopList() {
  const listEl = document.getElementById("nationPopList");
  const clearBtn = document.getElementById("nationPopClear");
  if (!listEl) return;
  const q = foldText((document.getElementById("nationPopSearch")?.value || "").trim());
  const selected = new Set(COL_FILTERS.nation?.codes || []);
  if (clearBtn) clearBtn.disabled = selected.size === 0;
  let items = q ? NATION_CATALOG.filter(c => c.search.includes(q)) : NATION_CATALOG.slice();
  if (!q && selected.size > 0) {
    items.sort((a, b) => {
      const sa = selected.has(a.key) ? 0 : 1;
      const sb = selected.has(b.key) ? 0 : 1;
      return sa !== sb ? sa - sb : a.name.localeCompare(b.name);
    });
  }
  if (!items.length) {
    listEl.innerHTML = `<div class="muted" style="padding:10px;text-align:center">No matching countries</div>`;
    return;
  }
  listEl.innerHTML = items.map(c => {
    const chk = selected.has(c.key);
    return `<label class="np-item ${chk ? "picked" : ""}">
      <input type="checkbox" ${chk ? "checked" : ""} onchange="toggleNationFilter('${esc(c.key)}', this.checked)">
      <img class="flag-ico" src="/flag/${encodeURIComponent(c.key)}.svg" alt="${esc(c.key)}">
      <span class="np-name">${esc(c.name)}</span>
      <span class="np-code">${esc(c.key)}${c.fifaText ? " · " + esc(c.fifaText) : ""}</span>
    </label>`;
  }).join("");
}

function toggleNationFilter(key, checked) {
  const cur = new Set(COL_FILTERS.nation?.codes || []);
  if (checked) cur.add(key);
  else cur.delete(key);
  if (cur.size > 0) COL_FILTERS.nation = { codes: Array.from(cur) };
  else delete COL_FILTERS.nation;
  savePrefs();
  updateNationFilterBtn();
  updateClearFilterBtn();
  renderNationPopList();
  if (STATE?.save) runQuery();
}

function clearNationFilter() {
  delete COL_FILTERS.nation;
  savePrefs();
  updateNationFilterBtn();
  updateClearFilterBtn();
  renderNationPopList();
  if (STATE?.save) runQuery();
}

function cancelFilterQuery() {
  clearTimeout(filterQueryTimer);
  filterQueryTimer = null;
}

function onPlayerFilterInput(event) {
  const el = event.target;
  if (!el.matches(PLAYER_FILTER_INPUTS)) return;
  if (el.dataset.fkey) {
    const filter = COL_FILTERS[el.dataset.fkey] ??= {};
    filter[el.dataset.side] = el.value;
    el.classList.toggle("active-f", Boolean(el.value.trim()));
    updateClearFilterBtn();
  }
  savePrefs(180);
  cancelFilterQuery();
  ++queryVersion;
  if (STATE?.save && !event.isComposing) {
    filterQueryTimer = setTimeout(runQuery, FILTER_IDLE_MS);
  }
}

async function changeCurrency() {
  const select = document.getElementById("currencySelect");
  select.disabled = true;
  try {
    const st = await api("/api/config", {currency: select.value, persist: true});
    STATE.config.currency = st.config.currency;
    PREFS.currency = st.config.currency;
  } catch (err) {
    select.value = activeCurrency();
    showSettingsError(err);
    return;
  } finally {
    select.disabled = false;
  }
  renderTable();
  reRenderDrawer();
  renderColModalBodyIfOpen();
  const hasMoneyFilter = ["wage_yr","wage_wk","value"].some(k => {
    const s = COL_FILTERS[k];
    return s && (String(s.min ?? "").trim() || String(s.max ?? "").trim());
  });
  if (hasMoneyFilter && STATE?.save) runQuery();
}

function renderColModalBodyIfOpen() {
  if (document.getElementById("colModalBackdrop")?.classList.contains("open")) renderColModalBody();
}

function activeRoleIds() {
  return visibleCols().filter(c => c.roleId).map(c => c.roleId);
}

function isRoleColActive(id) {
  return PREFS.visible.includes("role:" + id);
}

// In Strict Empirical mode, all 79 FM27 roles collapse into 10 distinct position weight profiles.
const STRICT_ROLE_GROUPS = [
  { id: "GK-IP", displayId: "GK", zone: "Goalkeepers", name: "Goalkeeper",
    members: ["GK-IP", "GK-OOP", "SK", "BGK", "NGK", "LHK"] },
  { id: "CB-IP", displayId: "CB", zone: "Centre-Backs", name: "Centre-Back",
    members: ["CB-IP", "CB-OOP", "WCB-IP", "WCB-OOP", "BCB", "NCB", "ACB", "OCB", "CCB", "SCB", "CWD", "SWD"] },
  { id: "FB-IP", displayId: "FB/WB", zone: "Full-Backs & Wing-Backs", name: "Full-Back / Wing-Back",
    members: ["FB-IP", "FB-OOP", "WB-IP", "WB-OOP", "PWB-IP", "PWB-OOP", "IFB", "IWB", "AWB", "HFB", "PFB", "HWB"] },
  { id: "DM-IP", displayId: "DM", zone: "Defensive Midfielders", name: "Defensive Midfielder",
    members: ["DM-IP", "DM-OOP", "DLP", "HB", "BBM", "BBP", "DDM", "PDM", "SDM", "WDM"] },
  { id: "CM-IP", displayId: "CM", zone: "Central Midfielders", name: "Central Midfielder",
    members: ["CM-IP", "CM-OOP", "WCM-IP", "WCM-OOP", "MPM", "PCM", "SCM"] },
  { id: "WM", displayId: "WM", zone: "Wide Midfielders & Wingers", name: "Wide Midfielder",
    members: ["WM", "WMF", "TWM", "OWM"] },
  { id: "W-IP", displayId: "WM/W", zone: "Wide Midfielders & Wingers", name: "Wide Midfielder / Winger (IP)",
    members: ["W-IP", "IW", "PW"] },
  { id: "AM-IP", displayId: "CM/AM", zone: "Attacking Midfielders", name: "Central / Attacking Midfielder (IP)",
    members: ["AM-IP", "AP", "CHM"] },
  { id: "AM-OOP", displayId: "AM/W", zone: "Attacking Midfielders", name: "Attacking Midfielder / Winger",
    members: ["W-OOP", "IOW", "IF", "WFD", "TW", "WOW", "AM-OOP", "FR", "SS", "OAM", "SAM", "TAM"] },
  { id: "CFD-IP", displayId: "ST", zone: "Forwards & Strikers", name: "Striker",
    members: ["CFD-IP", "CFD-OOP", "DLF", "CHF", "F9", "P", "TF", "OCF", "SCF", "TCF"] },
];
const STRICT_GROUP_BY_MEMBER = Object.fromEntries(
  STRICT_ROLE_GROUPS.flatMap(g => g.members.map(m => [m, g]))
);

function isStrictRatingMode() {
  return (STATE?.config?.dwrs?.rating_mode || document.getElementById("cfgRatingMode")?.value || "strict") === "strict";
}

function isSimplifiedRoleMode() {
  return isStrictRatingMode() && PREFS.simplifyRoles === true;
}

function syncRoleSimplifyBar() {
  const bar = document.getElementById("roleSimplifyBar");
  const chk = document.getElementById("chkSimplifyRoles");
  const hint = document.getElementById("roleSimplifyHint");
  const lbl = bar?.querySelector("label");
  if (!bar || !chk) return;
  const strict = isStrictRatingMode();
  chk.disabled = !strict;
  chk.checked = strict && PREFS.simplifyRoles === true;
  lbl?.classList.toggle("is-disabled", !strict);
  if (hint) {
    const total = (STATE?.roles || []).length || 79;
    hint.textContent = !strict ? "Positional mode only" : (chk.checked ? `${STRICT_ROLE_GROUPS.length} positional groups` : `${total} role-specific`);
  }
}

function toggleSimplifyRoles(checked) {
  PREFS.simplifyRoles = Boolean(checked);
  savePrefs();
  syncRoleSimplifyBar();
  const list = document.getElementById("selectionPopList");
  if (list) list.scrollTop = 0;
  updateRolePickerBtn();
  if (pickerKind === "roles") renderSelectionList();
  renderColModalBodyIfOpen();
  if (STATE?.save && activeRoleIds().length) runQuery();
  else if (STATE) renderTable();
}

function buildSimplifiedRoleItems() {
  const byId = Object.fromEntries((STATE?.roles || []).map(r => [r.id, r]));
  return STRICT_ROLE_GROUPS.map(g => {
    const memberRoles = g.members.map(id => byId[id] || { id, name: id, zone: g.zone });
    const searchText = [
      g.displayId, g.id, g.name, g.zone,
      ...memberRoles.flatMap(r => [r.id, r.name, roleColLabel(r)]),
    ].join(" ");
    const membersTitle = `Same positional rating (${g.members.length} roles):\n`
      + memberRoles.map(r => `• ${roleColLabel(r)} — ${r.name}`).join("\n");
    return { ...g, searchText, membersTitle };
  });
}

function updateRolePickerBtn() {
  const btn = document.getElementById("rolePickerBtn");
  const lbl = document.getElementById("roleBtnLabel");
  if (!btn || !lbl) return;
  const ids = activeRoleIds();
  btn.classList.toggle("active-r", ids.length > 0);
  if (!ids.length) {
    lbl.textContent = "Target Roles";
  } else if (ids.length === 1) {
    lbl.textContent = (isSimplifiedRoleMode() ? "Pos: " : "Role: ") + roleDisplayLabel(ids[0]);
  } else {
    const firstLbl = roleDisplayLabel(ids[0]);
    lbl.textContent = `${isSimplifiedRoleMode() ? "Pos: " : "Roles: "}${firstLbl} (+${ids.length - 1})`;
  }
}

const POSITION_NAMES = {
  GK: "Goalkeeper", "D (C)": "Central defender", "D (L)": "Left defender", "D (R)": "Right defender",
  "WB (L)": "Left wing-back", "WB (R)": "Right wing-back", DM: "Defensive midfielder",
  "M (C)": "Central midfielder", "M (L)": "Left midfielder", "M (R)": "Right midfielder",
  "AM (C)": "Central attacking midfielder", "AM (L)": "Left attacking midfielder",
  "AM (R)": "Right attacking midfielder", "ST (C)": "Striker",
};
let pickerKind = "roles";
let visiblePickerItems = [];

function selectedPositionIds() {
  const spec = COL_FILTERS.positions;
  if (Array.isArray(spec?.codes)) return spec.codes;
  // Old profiles stored the header's substring filter. Keep it until the user changes it.
  const text = String(spec?.text || "").trim().toLowerCase();
  return text ? (STATE?.positions || []).filter(id => id.toLowerCase().includes(text)) : [];
}

function positionButtonLabel() {
  const spec = COL_FILTERS.positions;
  if (!spec?.codes?.length) return spec?.text?.trim() || "Positions...";
  return spec.codes.length === 1 ? spec.codes[0] : spec.codes[0] + " (+" + (spec.codes.length - 1) + ")";
}

function setPositionFilter(ids) {
  if (ids.length) COL_FILTERS.positions = { codes: ids };
  else delete COL_FILTERS.positions;
  const btn = document.getElementById("positionFilterBtn");
  if (btn) {
    btn.textContent = positionButtonLabel();
    btn.classList.toggle("active-f", ids.length > 0);
  }
  savePrefs();
  updateClearFilterBtn();
  renderSelectionList();
  if (STATE?.save) runQuery();
}

function normalizeSkillIds(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const val of raw) {
    if (typeof val === "boolean") continue;
    const n = Number(val);
    if (Number.isInteger(n) && n >= 0 && n <= 255 && !out.includes(n)) out.push(n);
  }
  return out;
}

function skillNameById(id) {
  const num = Number(id);
  const found = (STATE?.skills || []).find(s => Number(s.id) === num);
  return found ? found.name : `Skill #${num}`;
}

function updateSkillModeBtns() {
  document.getElementById("btnSkillModeAll")?.classList.toggle("active", MODAL_SKILL_MODE !== "any");
  document.getElementById("btnSkillModeAny")?.classList.toggle("active", MODAL_SKILL_MODE === "any");
}

function setModalSkillMode(mode) {
  MODAL_SKILL_MODE = mode === "any" ? "any" : "all";
  updateSkillModeBtns();
  updateModalSkillsBtn();
}

function updateModalSkillsBtn() {
  const btn = document.getElementById("afSkillsBtn");
  const lbl = document.getElementById("afSkillsBtnLabel");
  if (!btn || !lbl) return;
  const ids = MODAL_SKILL_IDS;
  btn.classList.toggle("active-f", ids.length > 0);
  if (!ids.length) {
    lbl.textContent = "Any Skill";
    btn.dataset.tipTitle = "Filter by Specific Special Skills";
    btn.dataset.tipBody = "Pick one or more player special skills. Click: single · Ctrl+Click: toggle · Shift+Click: range A→B.";
  } else if (ids.length === 1) {
    const name = skillNameById(ids[0]);
    lbl.textContent = name;
    btn.dataset.tipTitle = "Selected Special Skill (1)";
    btn.dataset.tipBody = "• " + name;
  } else {
    const first = skillNameById(ids[0]);
    const modeLabel = MODAL_SKILL_MODE === "any" ? "Any" : "All";
    lbl.textContent = `${MODAL_SKILL_MODE === "any" ? "Any: " : ""}${first} (+${ids.length - 1})`;
    btn.dataset.tipTitle = `Selected Special Skills (${ids.length} · Match ${modeLabel})`;
    btn.dataset.tipBody = ids.map(id => "• " + skillNameById(id)).join("\n");
  }
  updateSkillModeBtns();
}

function closeSelectionPop() {
  const pop = document.getElementById("selectionPop");
  pop.style.display = "none";
  pop.classList.remove("skills-pop");
  document.getElementById("positionFilterBtn")?.setAttribute("aria-expanded", "false");
  document.getElementById("afSkillsBtn")?.setAttribute("aria-expanded", "false");
}

function toggleSelectionPop(e, kind) {
  e.stopPropagation();
  hideTip();
  closeColCtxMenu();
  closeNationPop();
  closeSavePop();
  closeExportPop();
  const pop = document.getElementById("selectionPop");
  const wasOpen = pop.style.display === "block" && pickerKind === kind;
  closeSelectionPop();
  if (wasOpen) return;
  pickerKind = kind;
  pop.classList.toggle("skills-pop", kind === "skills");
  const modeWrap = document.getElementById("skillMatchModeWrap");
  if (modeWrap) modeWrap.hidden = kind !== "skills";
  if (kind === "skills") updateSkillModeBtns();
  const simplifyBar = document.getElementById("roleSimplifyBar");
  if (simplifyBar) simplifyBar.hidden = kind !== "roles";
  if (kind === "roles") syncRoleSimplifyBar();
  const btn = e.currentTarget;
  const search = document.getElementById("selectionPopSearch");
  search.value = "";
  search.placeholder = kind === "positions"
    ? "Search positions..."
    : (kind === "skills" ? "Search special skills (killer, cuts, tempo...)" : "Search role (TW, OOP, AF, Forward...)");
  renderSelectionList();
  showAnchoredPop(pop, btn, search);
  if (kind === "positions" || kind === "skills") btn.setAttribute("aria-expanded", "true");
}

function renderSelectionList() {
  const isPosition = pickerKind === "positions";
  const isSkills = pickerKind === "skills";
  const isSimplified = !isPosition && !isSkills && isSimplifiedRoleMode();
  if (!isPosition && !isSkills) syncRoleSimplifyBar();
  const query = document.getElementById("selectionPopSearch").value;
  const selected = new Set(isPosition ? selectedPositionIds() : (isSkills ? MODAL_SKILL_IDS : activeRoleIds()));
  const clear = document.getElementById("selectionPopClear");
  clear.disabled = !selected.size && !(isPosition && COL_FILTERS.positions?.text);
  const items = isPosition
    ? (STATE?.positions || []).map(id => ({id, name: POSITION_NAMES[id] || id}))
    : (isSkills ? (STATE?.skills || []).map(s => ({id: Number(s.id), name: s.name})) : (isSimplified ? buildSimplifiedRoleItems() : (STATE?.roles || [])));
  visiblePickerItems = items.filter(item => {
    if (isSkills) return matchesSearch(item.name, query);
    if (item.searchText) return matchesSearch(item.searchText, query);
    const aliases = isPosition ? item.id.replace(/[^A-Z]/g, "") : roleColLabel(item);
    return matchesSearch([item.id, item.name, aliases, item.phase, item.zone].join(" "), query);
  });
  const list = document.getElementById("selectionPopList");
  if (!visiblePickerItems.length) {
    list.innerHTML = '<div class="muted" style="padding:10px;text-align:center">No matching ' + (isSkills ? 'special skills' : pickerKind) + '</div>';
    return;
  }
  if (isSkills) {
    list.innerHTML = visiblePickerItems.map((item, idx) => {
      const picked = selected.has(item.id);
      return `<div class="rp-item ${picked ? "selected" : ""}" onclick="pickSelection(event, ${idx})">
        <input type="checkbox" aria-label="${esc(item.name)}" ${picked ? "checked" : ""} onclick="event.stopPropagation(); pickSelection(event, ${idx}, true)">
        <span class="rp-name">${esc(item.name)}</span>
      </div>`;
    }).join("");
    return;
  }
  let prevZone = null;
  list.innerHTML = visiblePickerItems.map((item, idx) => {
    const picked = item.members ? item.members.some(m => selected.has(m)) : selected.has(item.id);
    const zone = item.zone && item.zone !== prevZone ? `<div class="rp-zone">${esc(item.zone)}</div>` : "";
    prevZone = item.zone;
    const phase = (isPosition || isSimplified) ? "" : `<span class="rp-phase ${item.phase === "oop" ? "oop" : ""}">${esc(String(item.phase || "ip").toUpperCase())}</span>`;
    const displayId = isPosition ? item.id : (item.displayId || roleColLabel(item));
    const tipAttr = item.membersTitle ? ` title="${esc(item.membersTitle)}"` : "";
    return `${zone}<div class="rp-item ${picked ? "selected" : ""}"${tipAttr} onclick="pickSelection(event, ${idx})">
      <input type="checkbox" aria-label="${esc(item.name || item.id)}" ${picked ? "checked" : ""} onclick="event.stopPropagation(); pickSelection(event, ${idx}, true)">
      <span class="rp-id">${esc(displayId)}</span>
      ${phase}<span class="rp-name">${esc(item.name)}</span>
    </div>`;
  }).join("");
}

function pickSelection(e, idx, checkbox = false) {
  const pickedItem = visiblePickerItems[idx];
  const id = pickedItem.id;
  const members = pickedItem.members || null;
  const isPosition = pickerKind === "positions";
  const isSkills = pickerKind === "skills";
  let selected = new Set(isPosition ? selectedPositionIds() : (isSkills ? MODAL_SKILL_IDS : activeRoleIds()));
  const additive = e.ctrlKey || e.metaKey;
  const existingMember = members ? members.find(m => selected.has(m)) : null;
  if (e.shiftKey) {
    const anchor = isPosition ? positionAnchorId : (isSkills ? skillAnchorId : roleAnchorId);
    let start = visiblePickerItems.findIndex(item => item.id === anchor || (item.members && item.members.includes(anchor)));
    if (start < 0) start = idx;
    if (!additive) selected.clear();
    for (const item of visiblePickerItems.slice(Math.min(start, idx), Math.max(start, idx) + 1)) {
      const keep = item.members ? item.members.find(m => selected.has(m)) : null;
      selected.add(keep || item.id);
    }
  } else {
    const anchorVal = existingMember || id;
    if (isPosition) positionAnchorId = anchorVal;
    else if (isSkills) skillAnchorId = anchorVal;
    else roleAnchorId = anchorVal;
    if (!additive && !checkbox) selected = new Set([existingMember || id]);
    else if (members ? Boolean(existingMember) : selected.has(id)) {
      if (members) {
        for (const m of members) selected.delete(m);
      } else {
        selected.delete(id);
      }
    } else {
      selected.add(id);
    }
  }
  if (isPosition) {
    setPositionFilter([...selected]);
  } else if (isSkills) {
    MODAL_SKILL_IDS = [...selected];
    updateModalSkillsBtn();
    renderSelectionList();
  } else {
    setActiveRoleCols([...selected]);
  }
}

function clearPickerSelection() {
  if (pickerKind === "positions") {
    positionAnchorId = null;
    setPositionFilter([]);
  } else if (pickerKind === "skills") {
    skillAnchorId = null;
    MODAL_SKILL_IDS = [];
    updateModalSkillsBtn();
    renderSelectionList();
  } else {
    roleAnchorId = null;
    setActiveRoleCols([]);
  }
}

function setActiveRoleCols(roleIds) {
  const want = new Set(roleIds);
  const removedKeys = [];
  let nextVis = PREFS.visible.filter(k => {
    if (!k.startsWith("role:")) return true;
    const id = k.slice(5);
    if (want.has(id)) return true;
    removedKeys.push(k);
    return false;
  });
  for (const k of removedKeys) delete COL_FILTERS[k];
  for (const id of want) {
    const k = "role:" + id;
    if (COL_MAP[k] && !nextVis.includes(k)) nextVis.push(k);
  }
  if (!nextVis.length) nextVis = ["name"];
  const keptSort = sortKeys.filter(k => !k.startsWith("role:") || want.has(k.slice(5)));
  if (keptSort.length) {
    if (keptSort.length !== sortKeys.length) setSortState(keptSort, sortDir, sortDirs);
  } else {
    setSortState([roleIds.length ? ("role:" + roleIds[0]) : "ca"], "desc");
  }
  PREFS.visible = nextVis;
  savePrefs();
  updateRolePickerBtn();
  renderSelectionList();
  renderColModalBodyIfOpen();
  renderTable();
  if (STATE?.save) runQuery();
}

/* Quick Filters Modal */
const MODAL_CF_NUM_MAP = [
  ["afAgeMin", "age", "min"], ["afAgeMax", "age", "max"],
  ["afCaMin", "ca", "min"], ["afCaMax", "ca", "max"],
  ["afPaMin", "pa", "min"], ["afPaMax", "pa", "max"],
  ["afGapMin", "gap", "min"], ["afDevMin", "dev_pct", "min"],
  ["afProfMin", "prof", "min"], ["afAmbMin", "amb", "min"], ["afDetMin", "det", "min"],
  ["afPresMin", "pres", "min"], ["afConsMin", "cons", "min"], ["afImpMin", "imp_m", "min"],
  ["afInjMax", "inj", "max"],
  ["afHMin", "height_cm", "min"], ["afHMax", "height_cm", "max"],
  ["afSkillMin", "skill_count", "min"], ["afSkillMax", "skill_count", "max"],
  ["afValMax", "value", "max"], ["afWageMax", "wage_yr", "max"],
];

function toggleFilterModal() {
  const bd = document.getElementById("filterModalBackdrop");
  if (!bd) return;
  if (bd.classList.contains("open")) { closeFilterModal(); return; }
  syncFilterModalFromState();
  setQfMsg("");
  cancelQuickFilterRename();
  renderQuickFiltersDropdown(STATE?.quick_filters || []);
  refreshQuickFiltersList().catch(() => {});
  bd.classList.add("open");
}

function closeFilterModal() {
  if (pickerKind === "skills") closeSelectionPop();
  cancelQuickFilterRename();
  document.getElementById("filterModalBackdrop")?.classList.remove("open");
}

/* Saved Quick Filter Filters (logic/quick_filters/*.json — separate from inline table filters) */
let QF_LIST = [];

function setQfMsg(msg, isErr = false) {
  const el = document.getElementById("qfMsg");
  if (!el) return;
  el.textContent = msg || "";
  el.classList.toggle("err", Boolean(isErr));
}

function renderQuickFiltersDropdown(list, selectedName = "") {
  QF_LIST = Array.isArray(list) ? list : [];
  const sel = document.getElementById("qfSelect");
  if (!sel) return;
  const prev = selectedName || sel.value || "";
  if (!QF_LIST.length) {
    sel.innerHTML = `<option value="">-- No saved quick filters yet --</option>`;
  } else {
    sel.innerHTML = QF_LIST.map(item => {
      const rTxt = item.rules ? ` (${item.rules})` : "";
      return `<option value="${esc(item.name)}">${esc(item.name)}${rTxt}</option>`;
    }).join("");
    if (prev && QF_LIST.some(x => x.name === prev)) sel.value = prev;
  }
  const hasAny = QF_LIST.length > 0;
  for (const id of ["btnQfLoad", "btnQfRename", "btnQfDelete"]) {
    const btn = document.getElementById(id);
    if (btn) btn.disabled = !hasAny;
  }
}

async function refreshQuickFiltersList(selectedName = "") {
  const res = await api("/api/quick_filters");
  if (STATE) STATE.quick_filters = res.quick_filters || [];
  renderQuickFiltersDropdown(res.quick_filters || [], selectedName);
  return res.quick_filters || [];
}

function captureQuickFilterModalSnapshot() {
  const adv = {};
  const gMode = document.getElementById("afGender")?.value || "exclude_women";
  if (gMode && gMode !== "exclude_women") adv.gender_mode = gMode;
  if (document.getElementById("afFree")?.checked) adv.free_transfer = true;
  const cExp = document.getElementById("afContract")?.value || "";
  if (cExp) adv.contract_expiry = cExp;
  const lMode = document.getElementById("afLoan")?.value || "";
  if (lMode) adv.loan_mode = lMode;
  const eu = document.getElementById("afEu")?.value || "";
  if (eu) adv.eu_mode = eu;
  const hg = document.getElementById("afHg")?.value || "";
  if (hg) adv.hg_mode = hg;
  const ft = document.getElementById("afFoot")?.value || "";
  if (ft) adv.foot_mode = ft;
  if (MODAL_SKILL_IDS.length) {
    adv.skill_ids = MODAL_SKILL_IDS.slice();
    if (MODAL_SKILL_MODE === "any") adv.skill_mode = "any";
  }
  const fields = {};
  for (const [elId] of MODAL_CF_NUM_MAP) {
    const val = (document.getElementById(elId)?.value || "").trim();
    if (val) fields[elId] = val;
  }
  return {
    adv_filters: adv,
    fields,
    scope: document.getElementById("afScope")?.value || "my_club",
    pos: document.getElementById("afPos")?.value || "",
  };
}

function applyQuickFilterSnapshotToModal(snap) {
  if (!snap || typeof snap !== "object") return;
  const adv = snap.adv_filters && typeof snap.adv_filters === "object" ? snap.adv_filters : {};
  const fields = snap.fields && typeof snap.fields === "object" ? snap.fields : {};
  document.getElementById("afGender").value = adv.gender_mode || "exclude_women";
  document.getElementById("afFree").checked = Boolean(adv.free_transfer);
  document.getElementById("afContract").value = adv.contract_expiry || "";
  document.getElementById("afLoan").value = adv.loan_mode || "";
  document.getElementById("afEu").value = adv.eu_mode || "";
  document.getElementById("afHg").value = adv.hg_mode || "";
  document.getElementById("afFoot").value = adv.foot_mode || "";
  if (snap.scope) document.getElementById("afScope").value = snap.scope;
  document.getElementById("afPos").value = snap.pos || "";
  MODAL_SKILL_IDS = normalizeSkillIds(adv.skill_ids);
  MODAL_SKILL_MODE = adv.skill_mode === "any" ? "any" : "all";
  skillAnchorId = null;
  updateModalSkillsBtn();
  for (const [elId, colKey] of MODAL_CF_NUM_MAP) {
    const el = document.getElementById(elId);
    if (!el) continue;
    const hidden = isColHiddenByPrivacy(colKey);
    el.value = hidden ? "" : (fields[elId] ?? "");
  }
}

async function saveQuickFilterAction() {
  const inp = document.getElementById("qfNameInput");
  const sel = document.getElementById("qfSelect");
  const rawName = (inp?.value || "").trim() || (sel?.value || "").trim();
  if (!rawName) {
    setQfMsg("Enter a name to save this Quick Filter.", true);
    inp?.focus();
    return;
  }
  try {
    const res = await api("/api/quick_filters/save", {
      name: rawName,
      overwrite: true,
      data: captureQuickFilterModalSnapshot(),
    });
    if (STATE) STATE.quick_filters = res.quick_filters;
    renderQuickFiltersDropdown(res.quick_filters, res.name);
    if (inp) inp.value = "";
    setQfMsg(`✓ Saved "${res.name}"`);
  } catch (err) {
    setQfMsg(err.message, true);
  }
}

async function loadSelectedQuickFilter() {
  const name = (document.getElementById("qfSelect")?.value || "").trim();
  if (!name) {
    setQfMsg("Select a saved Quick Filter first.", true);
    return;
  }
  try {
    const res = await api("/api/quick_filters/load", { name });
    applyQuickFilterSnapshotToModal(res.filter);
    setQfMsg(`✓ Loaded "${res.name}" — click Apply Filters to run`);
  } catch (err) {
    setQfMsg(err.message, true);
  }
}

function openQuickFilterRename() {
  const name = (document.getElementById("qfSelect")?.value || "").trim();
  if (!name) {
    setQfMsg("Select a saved Quick Filter to rename.", true);
    return;
  }
  const bar = document.getElementById("qfRenameBar");
  const inp = document.getElementById("qfRenameInput");
  if (bar) bar.hidden = false;
  if (inp) {
    inp.value = name;
    inp.focus();
    inp.select();
  }
}

function cancelQuickFilterRename() {
  const bar = document.getElementById("qfRenameBar");
  if (bar) bar.hidden = true;
}

async function confirmQuickFilterRename() {
  const oldName = (document.getElementById("qfSelect")?.value || "").trim();
  const newName = (document.getElementById("qfRenameInput")?.value || "").trim();
  if (!oldName || !newName) {
    setQfMsg("Enter a valid new name.", true);
    return;
  }
  try {
    const res = await api("/api/quick_filters/rename", { old_name: oldName, new_name: newName, overwrite: false });
    if (STATE) STATE.quick_filters = res.quick_filters;
    renderQuickFiltersDropdown(res.quick_filters, res.name);
    cancelQuickFilterRename();
    setQfMsg(`✓ Renamed to "${res.name}"`);
  } catch (err) {
    setQfMsg(err.message, true);
  }
}

async function deleteSelectedQuickFilter() {
  const name = (document.getElementById("qfSelect")?.value || "").trim();
  if (!name) {
    setQfMsg("Select a saved Quick Filter to delete.", true);
    return;
  }
  try {
    const res = await api("/api/quick_filters/delete", { name });
    if (STATE) STATE.quick_filters = res.quick_filters;
    renderQuickFiltersDropdown(res.quick_filters);
    cancelQuickFilterRename();
    setQfMsg(`✓ Deleted "${name}"`);
  } catch (err) {
    setQfMsg(err.message, true);
  }
}

function syncFilterModalFromState() {
  document.getElementById("afGender").value = ADV_FILTERS.gender_mode || "exclude_women";
  document.getElementById("afFree").checked = Boolean(ADV_FILTERS.free_transfer);
  document.getElementById("afContract").value = ADV_FILTERS.contract_expiry || "";
  document.getElementById("afLoan").value = ADV_FILTERS.loan_mode || "";
  document.getElementById("afEu").value = ADV_FILTERS.eu_mode || "";
  document.getElementById("afHg").value = ADV_FILTERS.hg_mode || "";
  document.getElementById("afFoot").value = ADV_FILTERS.foot_mode || "";
  document.getElementById("afScope").value = document.getElementById("fScope").value;
  document.getElementById("afPos").value = document.getElementById("fPos").value;
  MODAL_SKILL_IDS = normalizeSkillIds(ADV_FILTERS.skill_ids);
  MODAL_SKILL_MODE = ADV_FILTERS.skill_mode === "any" ? "any" : "all";
  skillAnchorId = null;
  updateModalSkillsBtn();
  const sym = moneySymbol();
  document.getElementById("afValLbl").textContent = `Max Value (${sym})`;
  document.getElementById("afWageLbl").textContent = `Max Yearly Wage (${sym}/yr)`;
  for (const [elId, colKey, side] of MODAL_CF_NUM_MAP) {
    const el = document.getElementById(elId);
    if (!el) continue;
    const hidden = isColHiddenByPrivacy(colKey);
    el.disabled = hidden;
    el.value = hidden ? "" : (COL_FILTERS[colKey]?.[side] ?? "");
    el.closest(".srow")?.classList.toggle("fm-hidden-row", hidden);
  }
}

function applyFilterModal() {
  ADV_FILTERS = {};
  const gMode = document.getElementById("afGender").value || "exclude_women";
  if (gMode && gMode !== "exclude_women") ADV_FILTERS.gender_mode = gMode;
  if (document.getElementById("afFree").checked) ADV_FILTERS.free_transfer = true;
  const cExp = document.getElementById("afContract").value;
  if (cExp) ADV_FILTERS.contract_expiry = cExp;
  const lMode = document.getElementById("afLoan").value;
  if (lMode) ADV_FILTERS.loan_mode = lMode;
  const eu = document.getElementById("afEu").value;
  if (eu) ADV_FILTERS.eu_mode = eu;
  const hg = document.getElementById("afHg").value;
  if (hg) ADV_FILTERS.hg_mode = hg;
  const ft = document.getElementById("afFoot").value;
  if (ft) ADV_FILTERS.foot_mode = ft;
  if (MODAL_SKILL_IDS.length) {
    ADV_FILTERS.skill_ids = MODAL_SKILL_IDS.slice();
    if (MODAL_SKILL_MODE === "any") ADV_FILTERS.skill_mode = "any";
  }

  document.getElementById("fScope").value = document.getElementById("afScope").value;
  document.getElementById("fClub").style.display = document.getElementById("fScope").value === "club" ? "" : "none";
  renderExportOptions();
  document.getElementById("fPos").value = document.getElementById("afPos").value;

  for (const [elId, colKey, side] of MODAL_CF_NUM_MAP) {
    const val = (document.getElementById(elId)?.value || "").trim();
    if (val) {
      if (!COL_FILTERS[colKey]) COL_FILTERS[colKey] = {};
      COL_FILTERS[colKey][side] = val;
    } else if (COL_FILTERS[colKey]) {
      delete COL_FILTERS[colKey][side];
      if (!Object.keys(COL_FILTERS[colKey]).length) delete COL_FILTERS[colKey];
    }
  }

  const fRow = document.getElementById("theadFilters");
  if (fRow) fRow.dataset.sig = "";
  closeFilterModal();
  savePrefs();
  renderTable();
  if (STATE?.save) runQuery();
}

function applyQuickFilterPreset(name) {
  if (name === "free") {
    document.getElementById("afFree").checked = true;
    document.getElementById("afContract").value = "";
    document.getElementById("afScope").value = "all";
  } else if (name === "bosman") {
    document.getElementById("afFree").checked = false;
    document.getElementById("afContract").value = "free_or_6";
    document.getElementById("afScope").value = "all";
  } else if (name === "exp12") {
    document.getElementById("afFree").checked = false;
    document.getElementById("afContract").value = "free_or_12";
    document.getElementById("afScope").value = "all";
  } else if (name === "eu") {
    document.getElementById("afEu").value = "eu";
  } else if (name === "wonderkids") {
    document.getElementById("afAgeMax").value = "21";
    if (!isColHiddenByPrivacy("pa")) document.getElementById("afPaMin").value = "150";
    document.getElementById("afScope").value = "all";
  } else if (name === "model_pros") {
    if (!isColHiddenByPrivacy("prof")) document.getElementById("afProfMin").value = "16";
    document.getElementById("afDetMin").value = "14";
  }
}

const PRIVACY_DEFAULTS = {
  hide_ca: false,
  hide_pa: false,
  hide_gap: false,
  hide_dev_pct: false,
  hide_proj_ca: false,
  hide_reputation: false,
  hide_hidden_attrs: [],
  exclude_hidden_from_ratings: false,
  attribute_masking_mode: "off",
  mask_style: "range_tight",
  mask_allow_own_club: true,
  mask_hide_unscouted_ratings: false,
};
const PRIVACY_HIDDEN_ATTR_META = [
  { key: "prof", name: "Professionalism", cat: "Match & Growth", matchGrowth: true },
  { key: "amb", name: "Ambition", cat: "Growth", matchGrowth: true },
  { key: "pres", name: "Pressure", cat: "Match Engine", matchGrowth: true },
  { key: "cons", name: "Consistency", cat: "Match Engine", matchGrowth: true },
  { key: "imp_m", name: "Important Matches", cat: "Match Engine", matchGrowth: true },
  { key: "inj", name: "Injury Proneness", cat: "Durability", matchGrowth: true },
  { key: "loyalty", name: "Loyalty", cat: "Personality", matchGrowth: false },
  { key: "adaptability", name: "Adaptability", cat: "Personality", matchGrowth: false },
  { key: "sportsmanship", name: "Sportsmanship", cat: "Match & Fair Play", matchGrowth: false },
  { key: "temperament", name: "Temperament", cat: "Personality", matchGrowth: false },
  { key: "controversy", name: "Controversy", cat: "Personality", matchGrowth: false },
  { key: "versatility", name: "Versatility", cat: "Retraining", matchGrowth: false },
  { key: "dirtiness", name: "Dirtiness", cat: "Discipline", matchGrowth: false },
];
const PRIVACY_REP_KEYS = new Set(["rep_current", "rep_home", "rep_world", "rep_bucket", "club_reputation"]);
const HIDDEN_NAME_TO_KEY = Object.fromEntries(PRIVACY_HIDDEN_ATTR_META.map(x => [x.name, x.key]));
let DRAFT_PRIVACY = { ...PRIVACY_DEFAULTS, hide_hidden_attrs: [] };

function activePrivacy() {
  const raw = STATE?.config?.privacy;
  return raw && typeof raw === "object" ? { ...PRIVACY_DEFAULTS, ...raw } : PRIVACY_DEFAULTS;
}

function isColHiddenByPrivacy(key) {
  const p = activePrivacy();
  if (key === "ca") return Boolean(p.hide_ca);
  if (key === "pa") return Boolean(p.hide_pa);
  if (key === "gap") return Boolean(p.hide_gap);
  if (key === "dev_pct" || key === "ga_dev_pct") return Boolean(p.hide_dev_pct);
  if (key === "proj_ca") return Boolean(p.hide_proj_ca);
  if (PRIVACY_REP_KEYS.has(key)) return Boolean(p.hide_reputation);
  if (Array.isArray(p.hide_hidden_attrs) && p.hide_hidden_attrs.includes(key)) return true;
  if (key.startsWith("attr:")) {
    const hKey = HIDDEN_NAME_TO_KEY[key.slice(5)];
    if (hKey && Array.isArray(p.hide_hidden_attrs) && p.hide_hidden_attrs.includes(hKey)) return true;
  }
  return false;
}

function isMaskedDisplayVal(v) {
  return typeof v === "string" && (v.includes("-") || v === "—" || v === "?" || v === "");
}

function renderStatValHtml(v, invert = false) {
  if (v == null || v === "") return `<span class="muted">—</span>`;
  if (isMaskedDisplayVal(v)) return `<span class="masked-val">${esc(v)}</span>`;
  return `<span class="${statClass(v, invert)}">${esc(v)}</span>`;
}

function visibleCols() {
  const cols = PREFS.visible.map(k => COL_MAP[k]).filter(c => c && !isColHiddenByPrivacy(c.key));
  return cols.length ? cols : (COL_MAP.name ? [COL_MAP.name] : []);
}

async function api(url, body=null, { signal } = {}) {
  const opts = body === null
    ? (signal ? { signal } : {})
    : { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body), ...(signal ? { signal } : {}) };
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

let CAN_PIN = false;
let IS_PINNED = false;

function updatePinBtn() {
  const btn = document.getElementById("btnPin");
  if (!btn) return;
  btn.hidden = !CAN_PIN;
  btn.classList.toggle("active", IS_PINNED);
  btn.textContent = IS_PINNED ? "Pinned" : "Pin";
}

async function toggleAlwaysOnTop() {
  if (!CAN_PIN) return;
  const btn = document.getElementById("btnPin");
  btn.disabled = true;
  try {
    const res = await api("/api/pin", { pinned: !IS_PINNED });
    IS_PINNED = Boolean(res.pinned);
    updatePinBtn();
  } catch (err) {
    document.getElementById("statusLine").textContent = "Error: " + err.message;
  } finally {
    btn.disabled = false;
  }
}

let zoomInFlight = false;
let queuedNativeZoom = null;

async function pushNativeZoom(pct) {
  if (!CAN_PIN) return;
  if (zoomInFlight) {
    queuedNativeZoom = pct;
    return;
  }
  zoomInFlight = true;
  let target = pct;
  try {
    while (target !== null) {
      queuedNativeZoom = null;
      await api("/api/zoom", { zoom: target });
      target = queuedNativeZoom;
    }
  } catch (err) {
    document.getElementById("statusLine").textContent = "Error: " + err.message;
  } finally {
    zoomInFlight = false;
  }
}

function applyZoom(rawVal, { persist = true, syncNative = true } = {}) {
  const z = clampZoom(rawVal);
  PREFS.zoom = z;
  const slider = document.getElementById("zoomSlider");
  const input = document.getElementById("zoomInput");
  if (slider) slider.value = String(Math.min(200, Math.max(50, z)));
  if (input) input.value = String(z);
  if (CAN_PIN) {
    document.documentElement.style.zoom = "";
    if (syncNative) pushNativeZoom(z);
  } else {
    document.documentElement.style.zoom = z === 100 ? "" : String(z / 100);
    if (PREFS.fitMode !== "auto" && LAST_RESULT.rows.length) renderTable();
  }
  if (persist) savePrefs();
}

function onZoomSlider(val) {
  applyZoom(val, { persist: true, syncNative: true });
}

function onZoomBox(val) {
  applyZoom(val, { persist: true, syncNative: true });
}

window.__syncNativeZoom = pct => {
  const z = clampZoom(pct);
  if (z === PREFS.zoom) return;
  applyZoom(z, { persist: true, syncNative: false });
};

function renderSaveOptions(saves, activeSave) {
  const btn = document.getElementById("saveDropBtn");
  const lbl = document.getElementById("saveBtnLabel");
  if (lbl) {
    lbl.textContent = activeSave?.name || "-- Pick Save (.fm) --";
  }
  if (btn) {
    btn.classList.toggle("active-e", Boolean(activeSave?.path));
    btn.title = activeSave?.path || "Click to browse live FM27 saves folder";
  }
  if (document.getElementById("savePop")?.style.display === "block") {
    renderSavePopList(saves, activeSave);
  }
}

function populateState(st, restoreForm = false) {
  const refreshForm = restoreForm || !STATE || Object.keys(FORMULA_CONTROLS).some(
    key => JSON.stringify(st.config[key]) !== JSON.stringify(STATE.config[key])
  ) || JSON.stringify(st.config?.privacy) !== JSON.stringify(STATE?.config?.privacy);
  STATE = st;
  if ("can_pin" in st) {
    CAN_PIN = Boolean(st.can_pin);
    IS_PINNED = Boolean(st.pinned);
    updatePinBtn();
  }
  if (Array.isArray(st.nations) && !NATION_CATALOG.length) {
    NATION_CATALOG = buildNationCatalog(st.nations);
  }
  if (Array.isArray(st.roles)) {
    registerDynamicRoleCols(st.roles);
  }
  if (Array.isArray(st.currencies) && st.currencies.length) {
    syncCurrencyCatalog(st.currencies);
  }
  PREFS.currency = st.config.currency;
  const curSel = document.getElementById("currencySelect");
  if (curSel) curSel.value = activeCurrency();
  const badge = document.getElementById("saveBadge");
  const reloadBtn = document.getElementById("btnReloadSave");
  const saves = st.files.saves || [];

  if (st.save) {
    badge.textContent = `${st.save.name} (${st.save.build}, ${st.save.game_date}) · ${st.save.player_count.toLocaleString()} players` + (st.save.managed_club ? ` · ${st.save.managed_club}` : "");
    badge.className = "pill ok";
    reloadBtn.disabled = false;
  } else {
    badge.textContent = "No save loaded";
    badge.className = "pill";
    reloadBtn.disabled = true;
  }
  renderSaveOptions(saves, st.save);

  renderExportOptions();

  const posSel = document.getElementById("fPos");
  const curPos = posSel.value;
  const posHtml = `<option value="">All Positions</option>` + st.positions.map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
  posSel.innerHTML = posHtml;
  posSel.value = curPos;

  const afPosSel = document.getElementById("afPos");
  if (afPosSel) {
    const curAfPos = afPosSel.value;
    afPosSel.innerHTML = posHtml;
    afPosSel.value = curAfPos;
  }

  updateRolePickerBtn();

  if (st.config?.ui) applyUiTheme(st.config.ui, true);
  syncSettingsFacepackUI(st.config?.facepack_dir || "");
  if (st.weighings) renderWeighingsDropdown(st.weighings);
  if (Array.isArray(st.quick_filters)) renderQuickFiltersDropdown(st.quick_filters);

  if (refreshForm) {
    for (const [section, controls] of Object.entries(FORMULA_CONTROLS)) {
      for (const [key, id] of Object.entries(controls)) {
        const el = document.getElementById(id);
        if (!el) continue;
        if (el.type === "checkbox") el.checked = Boolean(st.config[section][key]);
        else {
          const fallback = key === "rating_mode" ? "strict"
            : (key === "dev_mode" ? "empirical"
            : (key === "gk_age_shift" ? 2.5 : (key === "annual_ca_scale" ? 15.0 : "")));
          el.value = st.config[section][key] ?? fallback;
        }
      }
    }
    syncDraftWeightsFromState();
    syncDraftRoleModsFromState();
    syncDraftCurvesFromState();
    syncDraftAgeCurveFromState();
    syncDraftPrivacyFromState();
    syncFormulaModeUI();
  }
  updatePrivacyBadge();
  renderProfileStatusUI();
}

let currentPage = 1;

function currentLimit() {
  return Math.max(1, Number(document.getElementById("fLimit").value || 200));
}

function totalPagesFor(total) {
  return Math.max(1, Math.ceil(Number(total || 0) / currentLimit()));
}

function stepPage(delta) {
  const maxPage = totalPagesFor(LAST_RESULT.total_matched);
  const next = currentPage + delta;
  if (next < 1 || next > maxPage) return;
  currentPage = next;
  runQuery(false);
}

function goToPage(rawVal) {
  const maxPage = totalPagesFor(LAST_RESULT.total_matched);
  const parsed = Math.round(Number(rawVal));
  const next = Math.min(maxPage, Math.max(1, Number.isFinite(parsed) && parsed > 0 ? parsed : 1));
  document.getElementById("pageInput").value = String(next);
  if (next === currentPage) return;
  currentPage = next;
  runQuery(false);
}

function updatePager() {
  const wrap = document.getElementById("pager");
  if (!wrap) return;
  const total = Number(LAST_RESULT.total_matched || 0);
  const totalPages = totalPagesFor(total);
  if (!STATE?.save || totalPages <= 1) {
    wrap.style.display = "none";
    return;
  }
  wrap.style.display = "";
  const input = document.getElementById("pageInput");
  input.max = String(totalPages);
  input.value = String(currentPage);
  document.getElementById("pageTotal").textContent = totalPages.toLocaleString();
  document.getElementById("btnPrevPage").disabled = currentPage <= 1;
  document.getElementById("btnNextPage").disabled = currentPage >= totalPages;
}

function isExportBypassedForScope() {
  return document.getElementById("fScope")?.value === "my_club";
}

function currentQueryParams() {
  normalizeVisibleSort();
  const sortBys = sortKeys.map(k => (COL_MAP[k] || COL_MAP["ca"]).server);
  const limit = currentLimit();
  const scope = document.getElementById("fScope").value;
  return {
    scope,
    club: document.getElementById("fClub").value,
    search: document.getElementById("fSearch").value,
    pos: document.getElementById("fPos").value,
    columns: PREFS.visible.slice(),
    roles: activeRoleIds(),
    role_col_strict: isSimplifiedRoleMode(),
    col_filters: buildServerColFilters(),
    adv_filters: { ...ADV_FILTERS },
    sort_by: sortBys[0],
    sort_bys: sortBys,
    sort_dir: sortDir,
    sort_dirs: Object.fromEntries(sortKeys.map((key, i) => [sortBys[i], sortDirs[key]])),
    limit,
    offset: (currentPage - 1) * limit,
    use_export: scope !== "my_club"
  };
}

function onScopeChange() {
  savePrefs();
  document.getElementById("fClub").style.display = document.getElementById("fScope").value === "club" ? "" : "none";
  renderExportOptions();
  runQuery();
}

let queryVersion = 0;
let queryPending = false;
async function runQuery(resetPage = true) {
  cancelFilterQuery();
  if (activeQueryCtrl) {
    try { activeQueryCtrl.abort(); } catch (_) {}
    activeQueryCtrl = null;
  }
  const version = ++queryVersion;
  queryPending = viewReady && Boolean(STATE?.save);
  if (!queryPending) return;
  if (resetPage) currentPage = 1;
  const ctrl = new AbortController();
  activeQueryCtrl = ctrl;
  document.getElementById("statusLine").textContent = "Querying...";
  try {
    let result = await api("/api/query", currentQueryParams(), { signal: ctrl.signal });
    if (version !== queryVersion || result.cancelled) return;
    const maxPage = totalPagesFor(result.total_matched);
    if (currentPage > maxPage && result.total_matched > 0) {
      currentPage = maxPage;
      result = await api("/api/query", currentQueryParams(), { signal: ctrl.signal });
      if (version !== queryVersion || result.cancelled) return;
    }
    if (result.save_path && STATE?.save?.path && result.save_path !== STATE.save.path) {
      populateState(await api("/api/init"));
      if (version !== queryVersion) return;
    }
    LAST_RESULT = result;
    renderTable();
  } catch (err) {
    if (err?.name === "AbortError" || version !== queryVersion) return;
    document.getElementById("statusLine").textContent = "Error: " + err.message;
  } finally {
    if (activeQueryCtrl === ctrl) activeQueryCtrl = null;
    if (version === queryVersion) queryPending = false;
  }
}

function rowSortValue(r, key) {
  if (key.startsWith("attr:")) return Number(r.attrs?.[key.slice(5)] ?? 0);
  if (key.startsWith("role:")) return Number(r.role_scores?.[key.slice(5)] ?? r.all_scores?.[key.slice(5)] ?? 0);
  if (key === "value") return Number(r.value_num ?? -1);
  if (key === "wage_yr") return Number(r.wage_yr_num ?? 0);
  if (key === "wage_wk") return Number(r.wage_wk_num ?? 0);
  if (key === "height_cm") return Number(r.height_num ?? 0);
  if (key === "pa") return r.pa === "" ? -1 : Number(r.pa);
  if (key === "skill_count") return r.skill_count == null ? -1 : Number(r.skill_count);
  return r[key];
}

function rowSumValue(r, key) {
  if (key.startsWith("attr:")) return Number(r.attrs?.[key.slice(5)] ?? 0) || 0;
  if (key.startsWith("role:")) return Number(r.role_scores?.[key.slice(5)] ?? r.all_scores?.[key.slice(5)] ?? 0) || 0;
  if (key === "value") return Number(r.value_num ?? 0) || 0;
  if (key === "wage_yr") return Number(r.wage_yr_num ?? 0) || 0;
  if (key === "wage_wk") return Number(r.wage_wk_num ?? 0) || 0;
  if (key === "height_cm") return Number(r.height_num ?? 0) || 0;
  const raw = r[key];
  if (raw === "" || raw == null) return 0;
  const n = Number(raw);
  return Number.isFinite(n) ? n : 0;
}

const NULL_LAST_SORT_KEYS = new Set([
  "skill_count", "rep_current", "rep_home", "rep_world", "rep_bucket", "club_reputation",
]);

function sortLoadedRowsInPlace() {
  const dir = sortDir === "desc" ? -1 : 1;
  if (sortKeys.length > 1) {
    LAST_RESULT.rows.sort((a, b) => {
      let sa = 0;
      let sb = 0;
      for (const k of sortKeys) {
        sa += rowSumValue(a, k);
        sb += rowSumValue(b, k);
      }
      return (sa - sb) * dir;
    });
    return;
  }
  const col = COL_MAP[sortKey];
  LAST_RESULT.rows.sort((a, b) => {
    if (NULL_LAST_SORT_KEYS.has(sortKey)) {
      const na = a[sortKey] == null;
      const nb = b[sortKey] == null;
      if (na !== nb) return na ? 1 : -1;
      if (na && nb) return 0;
      return (Number(a[sortKey]) - Number(b[sortKey])) * dir;
    }
    const va = rowSortValue(a, sortKey);
    const vb = rowSortValue(b, sortKey);
    if (col && col.num) return (Number(va ?? -1) - Number(vb ?? -1)) * dir;
    return String(va ?? "").localeCompare(String(vb ?? "")) * dir;
  });
}

function applySortUpdate() {
  savePrefs();
  if (!STATE?.save) {
    renderTable();
  } else if (queryPending || LAST_RESULT.total_matched > LAST_RESULT.returned || sortKeys.some(k => sortDirs[k] !== sortDir)) {
    runQuery();
  } else {
    sortLoadedRowsInPlace();
    renderTable();
  }
}

function toggleSortDir(e) {
  if (e) e.stopPropagation();
  const flipped = Object.fromEntries(sortKeys.map(k => [k, sortDirs[k] === "desc" ? "asc" : "desc"]));
  setSortState(sortKeys, sortDir, flipped);
  applySortUpdate();
}

function clearMultiSort(e) {
  if (e) e.stopPropagation();
  if (sortKeys.length <= 1) return;
  setSortState([sortKeys[0]], sortDir);
  applySortUpdate();
}

function removeMultiSortCol(key) {
  if (sortKeys.length <= 1 || !sortKeys.includes(key)) return false;
  setSortState(sortKeys.filter(k => k !== key), sortDir, sortDirs);
  applySortUpdate();
  return true;
}

function onHeaderClick(e, key) {
  if (suppressHeaderClick) return;
  const col = COL_MAP[key];
  const isMulti = Boolean(e && (e.ctrlKey || e.metaKey));
  if (isMulti) {
    if (!col || !col.num) {
      setSortState([key], "asc");
    } else {
      const cur = sortKeys.filter(k => COL_MAP[k]?.num);
      if (!cur.includes(key)) {
        setSortState([...cur, key], "desc", sortDirs);
      } else if (sortDirs[key] === "asc" && cur.length > 1) {
        setSortState(cur.filter(k => k !== key), sortDir, sortDirs);
      } else {
        setSortState(cur, sortDir, {...sortDirs, [key]: sortDirs[key] === "desc" ? "asc" : "desc"});
      }
    }
  } else if (sortKeys.includes(key)) {
    toggleSortDir(e);
    return;
  } else {
    setSortState([key], col && !col.num ? "asc" : "desc");
  }
  applySortUpdate();
}

function cellTextForMeasure(r, col) {
  if (col.key === "skill_count") return r.skill_count != null ? String(r.skill_count) : "-";
  if (!col.attrName && !col.roleId && r[col.key] == null) return "";
  if (col.attrName) return String(r.attrs?.[col.attrName] ?? "");
  if (col.roleId) {
    const v = r.role_scores?.[col.roleId] ?? r.all_scores?.[col.roleId];
    return v != null ? Number(v).toFixed(1) : "-";
  }
  if (col.key === "wage_yr") return r.wage_yr_num > 0 ? formatMoney(r.wage_yr_num) : "";
  if (col.key === "wage_wk") return r.wage_wk_num > 0 ? formatMoney(r.wage_wk_num) : "";
  if (col.key === "value") return r.value_num >= 0 ? formatMoney(r.value_num) : "";
  if (col.key === "best_ip_score") return `${r.best_ip_role} ${r.best_ip_score.toFixed(1)}`;
  if (col.key === "best_oop_score") return `${r.best_oop_role} ${r.best_oop_score.toFixed(1)}`;
  if (col.key === "pure_ip_score") return `${r.pure_ip_role} ${r.pure_ip_score.toFixed(1)}`;
  if (col.key === "pure_oop_score") return `${r.pure_oop_role} ${r.pure_oop_score.toFixed(1)}`;
  if (col.key === "dev_pct" || col.key === "ga_dev_pct") return `${Number(r[col.key] ?? 0).toFixed(1)}%`;
  if (col.key === "proj_ca") return String(Math.trunc(r.proj_ca));
  return String(r[col.key] ?? "");
}

const ELASTIC_TEXT_COLS = new Set(["name", "club", "positions", "squad_status"]);
let HEADER_W_CACHE_KEY = "";
let HEADER_W_CACHE = Object.create(null);

function activeTableFontSizes() {
  const cs = getComputedStyle(document.documentElement);
  const basePx = parseFloat(cs.getPropertyValue("--font-base")) || 13.5;
  const padX = parseFloat(cs.getPropertyValue("--cell-pad-x")) || 9;
  return {
    key: `${basePx}|${padX}`,
    headFont: `600 ${Math.max(10.5, basePx - 2).toFixed(1)}px -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif`,
    cellFont: `${basePx.toFixed(1)}px -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif`,
    cellPad: Math.round(padX * 2) + 6,
  };
}

function measureTextPx(text, font) {
  measureCtx.font = font;
  return Math.ceil(measureCtx.measureText(String(text || "")).width);
}

function cachedHeaderWidth(col, fonts) {
  if (HEADER_W_CACHE_KEY !== fonts.key) {
    HEADER_W_CACHE_KEY = fonts.key;
    HEADER_W_CACHE = Object.create(null);
  }
  const label = colLabel(col);
  const ck = col.key + "|" + label;
  let hw = HEADER_W_CACHE[ck];
  if (hw === undefined) {
    hw = measureTextPx(label, fonts.headFont) + 28;
    HEADER_W_CACHE[ck] = hw;
  }
  return hw;
}

function measureColumnMetrics(col, fonts = activeTableFontSizes(), scanRows = false) {
  const headW = cachedHeaderWidth(col, fonts);
  const elastic = ELASTIC_TEXT_COLS.has(col.key);
  const minFloor = Math.max(col.minW || 46, col.num ? 50 : 62);
  let ideal = Math.max(minFloor, headW, col.defW || minFloor);
  let compactIdeal = Math.max(minFloor - 4, headW - 6, Math.round((col.defW || minFloor) * (elastic ? 0.82 : 0.86)));

  if (scanRows && LAST_RESULT.rows.length) {
    const sample = LAST_RESULT.rows.slice(0, 60);
    let maxContent = 0;
    for (const r of sample) {
      let cw = 0;
      if (col.key === "nation") {
        cw = ((r.nation_keys?.length || 1) * 24) + 18;
      } else {
        const txt = cellTextForMeasure(r, col);
        if (txt) cw = measureTextPx(txt, fonts.cellFont) + fonts.cellPad;
      }
      if (cw > maxContent) maxContent = cw;
    }
    if (maxContent > 0) {
      ideal = Math.max(minFloor, headW, Math.min(340, maxContent));
      compactIdeal = Math.max(minFloor - 4, headW - 6, Math.min(240, maxContent));
    }
  }

  const minFit = elastic ? Math.max(82, Math.min(minFloor, 120)) : Math.max(44, Math.min(ideal, Math.max(minFloor - 4, headW - 8)));
  return {
    minW: minFit,
    idealW: ideal,
    compactW: Math.max(minFit, Math.min(ideal, compactIdeal)),
    maxW: elastic ? Math.max(ideal + 90, 280) : Math.max(ideal + 24, 110),
    elastic,
  };
}

function measureColumnFitWidth(col) {
  return measureColumnMetrics(col, activeTableFontSizes(), true).idealW;
}

function computeColWidths(vcols) {
  const wrap = document.getElementById("tableWrap");
  const wrapW = Math.max(320, (wrap?.clientWidth || window.innerWidth || 1024) - 2);
  const mode = PREFS.fitMode;
  const fonts = activeTableFontSizes();
  const scanRows = mode === "auto";
  const metrics = vcols.map(c => measureColumnMetrics(c, fonts, scanRows));

  if (mode === "auto") {
    return vcols.map((c, i) => PREFS.widths[c.key] || metrics[i].idealW);
  }

  const locked = vcols.map(c => Boolean(PREFS.widths[c.key]));
  const base = vcols.map((c, i) => {
    if (locked[i]) return PREFS.widths[c.key];
    return mode === "compact" ? metrics[i].compactW : Math.min(metrics[i].idealW, metrics[i].elastic ? 230 : metrics[i].idealW);
  });
  const mins = vcols.map((c, i) => locked[i] ? Math.max(38, PREFS.widths[c.key]) : (mode === "compact" ? Math.max(40, metrics[i].minW - 4) : metrics[i].minW));
  const widths = base.slice();
  let total = widths.reduce((a, b) => a + b, 0);

  if (total < wrapW) {
    // Expand cleanly: prefer elastic text columns first (Name, Club, Positions), then evenly across unlocked columns.
    let slack = wrapW - total;
    const elasticIdx = vcols.map((_, i) => i).filter(i => !locked[i] && metrics[i].elastic);
    const flexIdx = elasticIdx.length ? elasticIdx : vcols.map((_, i) => i).filter(i => !locked[i]);
    const capSlack = flexIdx.reduce((s, i) => s + Math.max(0, metrics[i].maxW - widths[i]), 0);
    if (flexIdx.length) {
      if (capSlack > 0) {
        const give = Math.min(slack, capSlack);
        for (const i of flexIdx) {
          const room = Math.max(0, metrics[i].maxW - widths[i]);
          const add = Math.floor((give * room) / capSlack);
          widths[i] += add;
          slack -= add;
        }
      }
      if (slack > 0) {
        const unlocked = vcols.map((_, i) => i).filter(i => !locked[i]);
        const targets = unlocked.length ? unlocked : vcols.map((_, i) => i);
        const per = Math.floor(slack / targets.length);
        let rem = slack - per * targets.length;
        for (const i of targets) {
          widths[i] += per + (rem > 0 ? 1 : 0);
          if (rem > 0) rem--;
        }
      }
    }
  } else if (total > wrapW) {
    // Shrink gently without crushing numeric headers: trim elastic text columns first, then proportionally down to safe min floors.
    let over = total - wrapW;
    const trimGroup = indices => {
      if (over <= 0) return;
      const room = indices.reduce((s, i) => s + Math.max(0, widths[i] - mins[i]), 0);
      if (room <= 0) return;
      const take = Math.min(over, room);
      for (const i of indices) {
        const r = Math.max(0, widths[i] - mins[i]);
        const cut = Math.min(r, Math.ceil((take * r) / room));
        widths[i] -= cut;
        over -= cut;
      }
    };
    trimGroup(vcols.map((_, i) => i).filter(i => !locked[i] && metrics[i].elastic));
    trimGroup(vcols.map((_, i) => i).filter(i => !locked[i] && !metrics[i].elastic));
  }
  return widths.map(w => Math.max(38, Math.round(w)));
}

function applyColWidths(widths) {
  document.getElementById("colgroup").innerHTML = widths.map(w => `<col style="width:${w}px">`).join("");
  const grid = document.getElementById("grid");
  const wrap = document.getElementById("tableWrap");
  const totalW = widths.reduce((a, b) => a + b, 0);
  const wrapW = (wrap?.clientWidth || 0) - 2;
  // Never crush columns narrower than their readable minimum: if totalW > wrapW, allow clean horizontal scrolling.
  grid.style.width = (PREFS.fitMode !== "auto" && totalW <= wrapW) ? "100%" : `${totalW}px`;
}

function statClass(val, invert=false) {
  const v = Number(val);
  if (val === "" || val == null || Number.isNaN(v) || v <= 0) return "";
  if (invert) {
    if (v <= 5) return "fm-elite";
    if (v <= 10) return "fm-avg";
    if (v <= 13) return "fm-good";
    return "lo";
  }
  if (v >= 20) return "fm-20";
  if (v >= 15) return "fm-elite";
  if (v >= 10) return "fm-good";
  if (v >= 6) return "fm-avg";
  return "fm-low";
}

function scoreClass(val) {
  const v = Number(val);
  return v >= 78 ? "hi" : (v >= 70 ? "" : (v < 62 ? "muted" : ""));
}

function renderFlags(keys) {
  const imgs = (keys || []).map(k => `<img class="flag-ico" src="/flag/${encodeURIComponent(k)}.svg" width="19" height="14" decoding="async" alt="${esc(k)}">`).join("");
  return `<span class="flag-strip">${imgs}</span>`;
}

function renderCell(r, col, idx) {
  const alignCls = col.center ? "center" : (col.num ? "num" : "");
  const cls = `${alignCls} ${idx === 0 ? "col-0" : ""}`.trim();
  const k = col.key;
  if (k === "skill_count") {
    const hasList = Array.isArray(r.skills);
    const count = hasList ? r.skills.length : (r.skill_count != null ? Number(r.skill_count) : null);
    const tipTitle = r.name ? `${r.name} — Special Skills` : "Special Skills";
    const tipBody = !hasList
      ? "Skill data unavailable"
      : (r.skills.length ? r.skills.map(s => `• ${s}`).join("\n") : "No special skills");
    const badge = count == null
      ? `<span class="muted">-</span>`
      : `<span class="skill-count${count > 0 ? " has-skills" : " no-skills"}">${count}</span>`;
    return `<td class="${cls} ss-cell" data-tip-instant="1" data-tip-title="${esc(tipTitle)}" data-tip-body="${esc(tipBody)}">${badge}</td>`;
  }
  if (!col.attrName && !col.roleId && r[k] == null) return `<td class="${cls}"></td>`;

  if (k === "name") {
    return `<td class="${cls} name-cell" data-cell-tip="1"><strong>${esc(r.name)}</strong></td>`;
  }
  if (k === "nation") {
    return `<td class="${cls} flag" data-tip-title="Nationality" data-tip-body="${esc(r.nation_code || 'Unknown')}">${renderFlags(r.nation_keys)}</td>`;
  }
  if (k === "wage_yr") return `<td class="${cls} money">${esc(r.wage_yr_num > 0 ? formatMoney(r.wage_yr_num) : "")}</td>`;
  if (k === "wage_wk") return `<td class="${cls} money">${esc(r.wage_wk_num > 0 ? formatMoney(r.wage_wk_num) : "")}</td>`;
  if (k === "value") return `<td class="${cls} money">${esc(r.value_num >= 0 ? formatMoney(r.value_num) : "")}</td>`;
  if (k === "positions") return `<td class="${cls}" data-cell-tip="1"><span class="tag">${esc(r.positions || "-")}</span></td>`;
  if (k === "gap") return `<td class="${cls} nat">${r.gap != null ? "+" + r.gap : "—"}</td>`;
  if (k === "dev_pct" || k === "ga_dev_pct") {
    if (r[k] == null) return `<td class="${cls} muted">—</td>`;
    const v = Number(r[k] ?? 0);
    const c = v >= 65 ? "hi" : (v >= 35 ? "mid" : "muted");
    return `<td class="${cls} ${c}">${v.toFixed(1)}%</td>`;
  }
  if (k === "proj_ca") return `<td class="${cls}">${r.proj_ca != null ? `<strong>${Math.trunc(r.proj_ca)}</strong>` : `<span class="muted">—</span>`}</td>`;
  if (k === "best_ip_score") return r.best_ip_score == null ? `<td class="${cls}"><span class="masked-val">—</span></td>` : `<td class="${cls} ${scoreClass(r.best_ip_score)}" data-cell-tip="1"><span class="role-pill">${esc(r.best_ip_role)}</span><strong>${r.best_ip_score.toFixed(1)}</strong></td>`;
  if (k === "best_oop_score") return r.best_oop_score == null ? `<td class="${cls}"><span class="masked-val">—</span></td>` : `<td class="${cls} ${scoreClass(r.best_oop_score)}" data-cell-tip="1"><span class="role-pill">${esc(r.best_oop_role)}</span><strong>${r.best_oop_score.toFixed(1)}</strong></td>`;
  if (k === "pure_ip_score") return r.pure_ip_score == null ? `<td class="${cls}"><span class="masked-val">—</span></td>` : `<td class="${cls} ${scoreClass(r.pure_ip_score)}" data-cell-tip="1"><span class="role-pill">${esc(r.pure_ip_role)}</span>${r.pure_ip_score.toFixed(1)}</td>`;
  if (k === "pure_oop_score") return r.pure_oop_score == null ? `<td class="${cls}"><span class="masked-val">—</span></td>` : `<td class="${cls} ${scoreClass(r.pure_oop_score)}" data-cell-tip="1"><span class="role-pill">${esc(r.pure_oop_role)}</span>${r.pure_oop_score.toFixed(1)}</td>`;
  if (col.roleId) {
    const raw = r.role_scores?.[col.roleId] ?? r.all_scores?.[col.roleId];
    if (raw == null) return `<td class="${cls}"><span class="${r.ratings_masked ? "masked-val" : "muted"}">—</span></td>`;
    return `<td class="${cls} ${scoreClass(raw || 0)}"><strong>${Number(raw).toFixed(1)}</strong></td>`;
  }
  if (col.attrName) {
    const v = r.attrs?.[col.attrName];
    return `<td class="${cls}">${renderStatValHtml(v)}</td>`;
  }
  if (["det","work_rate","prof","amb","pres","cons","imp_m","nat_fit","pace","acc","sta","jmp","left_foot","right_foot","loyalty","adaptability","sportsmanship","temperament","versatility"].includes(k)) {
    return `<td class="${cls}">${renderStatValHtml(r[k])}</td>`;
  }
  if (k === "inj" || k === "dirtiness" || k === "controversy") {
    return `<td class="${cls}">${renderStatValHtml(r[k], true)}</td>`;
  }
  if (k === "avg_rating") return `<td class="${cls}">${r.avg_rating != null ? r.avg_rating.toFixed(2) : "-"}</td>`;
  return `<td class="${cls}" data-cell-tip="1">${esc(r[k] ?? "")}</td>`;
}

function renderFilterCellHtml(c, idx) {
  const cls = idx === 0 ? "col-0" : "";
  const spec = COL_FILTERS[c.key] || {};
  if (c.num) {
    const vmin = String(spec.min ?? "");
    const vmax = String(spec.max ?? "");
    return `<th class="${cls}">
      <div class="f-range">
        <input class="col-f ${vmin.trim() ? "active-f" : ""}" type="text" inputmode="decimal" placeholder="min" value="${esc(vmin)}" data-fkey="${esc(c.key)}" data-side="min" onclick="event.stopPropagation()" onmousedown="event.stopPropagation()">
        <input class="col-f ${vmax.trim() ? "active-f" : ""}" type="text" inputmode="decimal" placeholder="max" value="${esc(vmax)}" data-fkey="${esc(c.key)}" data-side="max" onclick="event.stopPropagation()" onmousedown="event.stopPropagation()">
      </div>
    </th>`;
  }
  if (c.key === "nation") {
    const active = Boolean(spec.codes?.length);
    return `<th class="${cls}">
      <button id="nationFilterBtn" type="button" class="col-f col-fbtn ${active ? "active-f" : ""}" onclick="toggleNationPop(event)" onmousedown="event.stopPropagation()">${nationBtnHtml()}</button>
    </th>`;
  }
  if (c.key === "positions") {
    const active = Boolean(spec.codes?.length || spec.text?.trim());
    return `<th class="${cls}"><button id="positionFilterBtn" type="button" class="col-f col-fbtn ${active ? "active-f" : ""}" aria-label="Filter positions" aria-controls="selectionPop" aria-expanded="false" onclick="toggleSelectionPop(event, 'positions')" onmousedown="event.stopPropagation()">${esc(positionButtonLabel())}</button></th>`;
  }
  const vtxt = spec.text || "";
  return `<th class="${cls}">
    <input class="col-f col-ftext ${vtxt.trim() ? "active-f" : ""}" type="text" placeholder="filter..." value="${esc(vtxt)}" data-fkey="${esc(c.key)}" data-side="text" onclick="event.stopPropagation()" onmousedown="event.stopPropagation()">
  </th>`;
}

const VIRTUAL_STATE = { start: -1, end: -1, rowH: 34, raf: 0 };

function getVirtualRowHeight() {
  const raw = getComputedStyle(document.documentElement).getPropertyValue("--row-h");
  const n = parseFloat(raw);
  return Number.isFinite(n) && n >= 18 ? n : 34;
}

function renderVirtualRows(force = false) {
  const tbody = document.getElementById("tbody");
  const wrap = document.getElementById("tableWrap");
  if (!tbody || !wrap || !STATE?.save) return;
  const rows = LAST_RESULT.rows || [];
  const n = rows.length;
  const vcols = visibleCols();
  if (!n) {
    VIRTUAL_STATE.start = 0;
    VIRTUAL_STATE.end = 0;
    tbody.innerHTML = "";
    return;
  }

  const rowH = getVirtualRowHeight();
  const openDrawerUid = document.getElementById("drawer").classList.contains("open") ? ACTIVE_DRAWER_PLAYER?.uid : null;
  let start = 0;
  let end = n;
  if (n > 80) {
    const viewH = wrap.clientHeight || 720;
    const scrollTop = Math.max(0, wrap.scrollTop);
    const overscan = 10;
    start = Math.max(0, Math.floor(scrollTop / rowH) - overscan);
    end = Math.min(n, Math.ceil((scrollTop + viewH) / rowH) + overscan);
  }
  if (!force && start === VIRTUAL_STATE.start && end === VIRTUAL_STATE.end && rowH === VIRTUAL_STATE.rowH) {
    return;
  }
  VIRTUAL_STATE.start = start;
  VIRTUAL_STATE.end = end;
  VIRTUAL_STATE.rowH = rowH;

  const parts = [];
  if (start > 0) {
    parts.push(`<tr class="vspacer" aria-hidden="true"><td colspan="${vcols.length}" style="height:${Math.round(start * rowH)}px;padding:0;border:0"></td></tr>`);
  }
  for (let idx = start; idx < end; idx++) {
    const r = rows[idx];
    const altCls = (idx & 1) ? "row-alt" : "";
    const actCls = openDrawerUid === r.uid ? "active-row" : "";
    const cls = altCls && actCls ? `${altCls} ${actCls}` : (altCls || actCls);
    parts.push(`<tr data-uid="${r.uid}"${cls ? ` class="${cls}"` : ""} onclick="onPlayerRowClick(event, ${r.uid})" oncontextmenu="onPlayerRowContext(event, ${r.uid})">${vcols.map((c, i) => renderCell(r, c, i)).join("")}</tr>`);
  }
  if (end < n) {
    parts.push(`<tr class="vspacer" aria-hidden="true"><td colspan="${vcols.length}" style="height:${Math.round((n - end) * rowH)}px;padding:0;border:0"></td></tr>`);
  }
  tbody.innerHTML = parts.join("");
}

function scheduleVirtualRows() {
  if (VIRTUAL_STATE.raf) return;
  VIRTUAL_STATE.raf = requestAnimationFrame(() => {
    VIRTUAL_STATE.raf = 0;
    renderVirtualRows(false);
  });
}

function renderTable() {
  hideTip();
  VIRTUAL_STATE.start = -1;
  VIRTUAL_STATE.end = -1;
  const vcols = visibleCols();
  const widths = computeColWidths(vcols);
  applyColWidths(widths);
  document.getElementById("colCount").textContent = String(vcols.length);

  const isMultiSort = sortKeys.length > 1;
  document.getElementById("thead").innerHTML = vcols.map((c, idx) => {
    const label = colLabel(c);
    const isSorted = sortKeys.includes(c.key);
    const ind = isSorted ? (isMultiSort ? "Σ" : "") + (sortDirs[c.key] === "desc" ? "▼" : "▲") : "";
    const cls = `${c.num ? "num" : ""} ${idx === 0 ? "col-0" : ""} ${isSorted ? (isMultiSort ? "sorted multi-sorted" : "sorted") : ""}`.trim();
    const instantAttr = c.roleId ? ' data-tip-instant="1"' : "";
    const sortHint = c.num ? " Ctrl-click to add highest first, again for lowest first, and once more (or Ctrl+right-click) to remove." : "";
    return `<th class="${cls}" data-key="${c.key}" data-tip-title="${esc(colTipTitle(c))}" data-tip-body="${esc(colTipBody(c) + sortHint)}"${instantAttr} onclick="onHeaderClick(event, '${c.key}')" oncontextmenu="onHeaderContext(event, '${c.key}')">
      <div class="th-inner"><span class="th-label">${esc(label)}</span><span class="sort-ind">${ind}</span></div>
      <div class="resizer" data-idx="${idx}" data-key="${c.key}"></div>
    </th>`;
  }).join("");

  const fRow = document.getElementById("theadFilters");
  const filterSig = vcols.map(c => c.key).join("|");
  if (fRow.dataset.sig !== filterSig) {
    fRow.innerHTML = vcols.map((c, idx) => renderFilterCellHtml(c, idx)).join("");
    fRow.dataset.sig = filterSig;
  }
  updateClearFilterBtn();

  attachResizers(vcols, widths);
  attachHeaderDragReorder();

  if (!STATE?.save) {
    document.getElementById("tbody").innerHTML = `<tr><td colspan="${vcols.length}" style="padding:28px;text-align:center;color:var(--muted)">No save loaded — click <strong>Save</strong> above to pick any live <code>.fm</code> save from your FM27 folder.</td></tr>`;
    document.getElementById("statusLine").textContent = "Waiting for save...";
    updatePager();
    updateToolbarButtons();
    return;
  }

  renderVirtualRows(true);

  const total = Number(LAST_RESULT.total_matched || 0);
  const returned = Number(LAST_RESULT.returned || 0);
  const offset = Number(LAST_RESULT.offset || 0);
  const rangeText = returned > 0
    ? `${(offset + 1).toLocaleString()}–${(offset + returned).toLocaleString()}`
    : "0";
  const totalPages = totalPagesFor(total);
  const pagePart = totalPages > 1
    ? ` <span class="st-dim">(Page ${currentPage}/${totalPages.toLocaleString()})</span>`
    : "";
  const expNote = STATE?.active_export
    ? (isExportBypassedForScope()
      ? ` · <span class="st-dim">CSV paused on My Club (${esc(STATE.active_export.name)})</span>`
      : ` · <span class="st-flt">Filter: ${esc(STATE.active_export.name)} (${Number(STATE.active_export.uids).toLocaleString()} UIDs)</span>`)
    : "";
  const sumNote = isMultiSort
    ? ` · <span class="st-sum" onclick="toggleSortDir(event)" title="Mixed directions give each column equal weight by rank. Click to reverse all directions.">${sortKeys.some(k => sortDirs[k] !== sortDir) ? "Rank sum" : "Sum"}: ${sortKeys.map(k => esc(colLabel(COL_MAP[k])) + (sortDirs[k] === "desc" ? " ▼" : " ▲")).join(" + ")}</span><button type="button" class="st-sum-x" onclick="clearMultiSort(event)" title="Return to single-column sort">×</button>`
    : "";
  document.getElementById("statusLine").innerHTML =
    `<span class="st-dim">Matched</span> <span class="st-num">${total.toLocaleString()}</span> · ` +
    `<span class="st-dim">Showing</span> <span class="st-num">${rangeText}</span>${pagePart} · ` +
    `<span class="st-num">${esc(LAST_RESULT.elapsed_ms)} ms</span>${sumNote}${expNote}`;
  updatePager();
  updateToolbarButtons();
}

function attachResizers(vcols, widths) {
  document.querySelectorAll(".resizer").forEach(handle => {
    handle.addEventListener("click", e => e.stopPropagation());
    handle.addEventListener("dblclick", e => {
      e.stopPropagation();
      const key = handle.dataset.key;
      const col = COL_MAP[key];
      if (!col) return;
      PREFS.widths[key] = measureColumnFitWidth(col);
      savePrefs();
      renderTable();
    });
    handle.addEventListener("mousedown", e => {
      e.stopPropagation();
      e.preventDefault();
      hideTip();
      const idx = Number(handle.dataset.idx);
      const key = handle.dataset.key;
      const startX = e.clientX;
      const startW = widths[idx];
      const colEls = document.querySelectorAll("#colgroup col");
      handle.classList.add("dragging");

      const onMove = ev => {
        const nextW = Math.max(38, Math.round(startW + (ev.clientX - startX)));
        widths[idx] = nextW;
        if (colEls[idx]) colEls[idx].style.width = nextW + "px";
        if (PREFS.fitMode !== "fit") {
          document.getElementById("grid").style.width = widths.reduce((a,b) => a+b, 0) + "px";
        }
      };
      const onUp = () => {
        handle.classList.remove("dragging");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        PREFS.widths[key] = widths[idx];
        savePrefs();
        suppressHeaderClick = true;
        setTimeout(() => { suppressHeaderClick = false; }, 120);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  });
}

let IS_DRAGGING_COL = false;

function reorderVisibleCol(fromKey, targetKey, insertAfter) {
  const arr = visibleCols().map(c => c.key);
  const fromIdx = arr.indexOf(fromKey);
  const targetIdxRaw = arr.indexOf(targetKey);
  if (fromIdx < 0 || targetIdxRaw < 0 || fromKey === targetKey) return;
  const [moved] = arr.splice(fromIdx, 1);
  let toIdx = arr.indexOf(targetKey);
  if (insertAfter) toIdx += 1;
  arr.splice(toIdx, 0, moved);
  PREFS.visible = arr;
  savePrefs();
  renderTable();
  renderColModalBodyIfOpen();
}

function attachHeaderDragReorder() {
  const ths = Array.from(document.querySelectorAll("#thead th"));
  const ghost = document.getElementById("colDragGhost");
  const wrap = document.getElementById("tableWrap");

  ths.forEach(srcTh => {
    srcTh.addEventListener("mousedown", e => {
      if (e.button !== 0 || e.ctrlKey || e.metaKey || e.target.closest(".resizer")) return;
      const fromKey = srcTh.dataset.key;
      const startX = e.clientX;
      const startY = e.clientY;
      let dragging = false;
      let dropKey = null;
      let dropAfter = false;

      const clearMarkers = () => ths.forEach(t => t.classList.remove("drop-left", "drop-right", "col-dragging"));

      const onMove = ev => {
        if (!dragging) {
          if (Math.hypot(ev.clientX - startX, ev.clientY - startY) < 6) return;
          dragging = true;
          IS_DRAGGING_COL = true;
          hideTip();
          closeColCtxMenu();
          closeNationPop();
          closeSelectionPop();
          srcTh.classList.add("col-dragging");
          ghost.textContent = srcTh.querySelector(".th-label")?.textContent || fromKey;
          ghost.style.display = "block";
          document.body.style.cursor = "grabbing";
        }

        ghost.style.left = (ev.clientX + 12) + "px";
        ghost.style.top = (ev.clientY + 12) + "px";

        const wr = wrap.getBoundingClientRect();
        if (ev.clientX < wr.left + 36) wrap.scrollLeft -= 14;
        else if (ev.clientX > wr.right - 36) wrap.scrollLeft += 14;

        clearMarkers();
        srcTh.classList.add("col-dragging");

        let hit = ths.find(t => {
          const r = t.getBoundingClientRect();
          return ev.clientX >= r.left && ev.clientX <= r.right;
        });
        if (!hit && ths.length) {
          const firstR = ths[0].getBoundingClientRect();
          hit = ev.clientX < firstR.left ? ths[0] : ths[ths.length - 1];
        }
        if (hit) {
          const hr = hit.getBoundingClientRect();
          dropAfter = ev.clientX >= (hr.left + hr.width / 2);
          dropKey = hit.dataset.key;
          if (dropKey !== fromKey) {
            hit.classList.add(dropAfter ? "drop-right" : "drop-left");
          }
        }
      };

      const onUp = () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        clearMarkers();
        ghost.style.display = "none";
        document.body.style.cursor = "";
        if (dragging) {
          dragging = false;
          IS_DRAGGING_COL = false;
          suppressHeaderClick = true;
          setTimeout(() => { suppressHeaderClick = false; }, 140);
          if (dropKey && dropKey !== fromKey) {
            reorderVisibleCol(fromKey, dropKey, dropAfter);
          }
        }
      };

      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  });
}

function updateToolbarButtons() {
  const bFit = document.getElementById("btnFit");
  const bCmp = document.getElementById("btnCompact");
  const bAut = document.getElementById("btnAuto");
  if (bFit) bFit.className = PREFS.fitMode === "fit" ? "active" : "";
  if (bCmp) bCmp.className = PREFS.fitMode === "compact" ? "active" : "";
  if (bAut) bAut.className = PREFS.fitMode === "auto" ? "active" : "";
  document.getElementById("btnFreeze").className = PREFS.freeze ? "active" : "";
  document.getElementById("tableWrap").classList.toggle("freeze-col0", PREFS.freeze);
}

function setLayoutMode(mode) {
  PREFS.fitMode = normalizeFitMode(mode);
  PREFS.widths = {};
  savePrefs();
  renderTable();
}

function resetWidths() {
  PREFS.widths = {};
  savePrefs();
  renderTable();
}

function toggleFreeze() {
  PREFS.freeze = !PREFS.freeze;
  savePrefs();
  updateToolbarButtons();
}

/* Popup Column Customizer */
function toggleColModal() {
  const modal = document.getElementById("colModalBackdrop");
  if (modal.classList.contains("open")) { closeColModal(); return; }
  modal.classList.add("open");
  renderColModalBody();
}

function closeColModal() {
  document.getElementById("colModalBackdrop").classList.remove("open");
}

function renderColModalBody() {
  document.getElementById("activeCount").textContent = String(PREFS.visible.length);
  document.getElementById("activeColList").innerHTML = PREFS.visible.map((key, idx) => {
    const c = COL_MAP[key];
    if (!c || isColHiddenByPrivacy(key)) return "";
    return `<div class="active-col-item">
      <span>${esc(colModalLabel(c))}</span>
      <div class="group">
        <button class="mini-btn" onclick="moveActiveCol(${idx}, -1)" ${idx === 0 ? "disabled" : ""}>↑</button>
        <button class="mini-btn" onclick="moveActiveCol(${idx}, 1)" ${idx === PREFS.visible.length - 1 ? "disabled" : ""}>↓</button>
        <button class="mini-btn" onclick="toggleCol('${esc(key)}', false)">✕</button>
      </div>
    </div>`;
  }).join("");

  const q = (document.getElementById("colSearch").value || "").trim();
  const cats = ["Bio","Money & Contract","Match Stats","Hidden & Dev","Reputation","DWRS Roles","Role Ratings","Physical","Mental","Technical","Goalkeeping"];
  document.getElementById("allColsPane").innerHTML = cats.map(cat => {
    if (cat === "Role Ratings" && isSimplifiedRoleMode()) {
      const groups = STRICT_ROLE_GROUPS.filter(g => !q || matchesSearch([g.displayId, g.name, ...g.members].join(" "), q));
      if (!groups.length) return "";
      const activeSet = new Set(activeRoleIds());
      return `<div class="cat-block">
        <h4>${esc(cat)}</h4>
        <div class="cat-grid">
          ${groups.map(g => {
            const c = COL_MAP["role:" + g.id];
            if (!c) return "";
            const picked = g.members.some(m => activeSet.has(m));
            return `<label class="chk-item" data-tip-title="${esc(colTipTitle(c))}" data-tip-body="${esc(colTipBody(c))}"><input type="checkbox" ${picked ? "checked" : ""} onchange="toggleStrictColGroup('${esc(g.id)}', this.checked)">${esc(g.displayId)}</label>`;
          }).join("")}
        </div>
      </div>`;
    }
    const items = ALL_COLS.filter(c => c.cat === cat && !isColHiddenByPrivacy(c.key) && (!q || matchesSearch(colLabel(c), q) || matchesSearch(colModalLabel(c), q) || (c.attrName && matchesSearch(c.attrName, q)) || matchesSearch(colTipTitle(c), q)));
    if (!items.length) return "";
    return `<div class="cat-block">
      <h4>${esc(cat)}</h4>
      <div class="cat-grid">
        ${items.map(c => `<label class="chk-item" data-tip-title="${esc(colTipTitle(c))}" data-tip-body="${esc(colTipBody(c))}"><input type="checkbox" ${PREFS.visible.includes(c.key) ? "checked" : ""} onchange="toggleCol('${esc(c.key)}', this.checked)">${esc(colModalLabel(c))}</label>`).join("")}
      </div>
    </div>`;
  }).join("");
}

function moveActiveCol(idx, delta) {
  const next = idx + delta;
  if (next < 0 || next >= PREFS.visible.length) return;
  const arr = PREFS.visible.slice();
  [arr[idx], arr[next]] = [arr[next], arr[idx]];
  PREFS.visible = arr;
  savePrefs();
  renderColModalBody();
  renderTable();
}

function normalizeVisibleSort() {
  const visKeys = visibleCols().map(c => c.key);
  let kept = sortKeys.filter(k => visKeys.includes(k) && COL_MAP[k] && !isColHiddenByPrivacy(k));
  if (kept.length > 1) {
    const nums = kept.filter(k => COL_MAP[k]?.num);
    kept = nums.length ? nums : [kept[0]];
  }
  if (kept.length) {
    setSortState(kept, sortDir, sortDirs);
    return;
  }
  const fallback = visKeys.includes("ca") ? "ca" : (visKeys.includes("best_ip_score") ? "best_ip_score" : (visKeys[0] || "name"));
  setSortState([fallback], COL_MAP[fallback]?.num ? "desc" : "asc");
}

// Quick Filters owns these bounds independently of the column layout.
function removeInlineFilter(key) {
  const spec = COL_FILTERS[key];
  if (!spec) return;
  const keep = {};
  for (const [, modalKey, side] of MODAL_CF_NUM_MAP) {
    if (modalKey === key && String(spec[side] ?? "").trim()) keep[side] = spec[side];
  }
  if (Object.keys(keep).length) COL_FILTERS[key] = keep;
  else delete COL_FILTERS[key];
}

function applyColPreset(name) {
  PREFS.visible = PRESETS[name].slice();
  normalizeVisibleSort();
  for (const key of Object.keys(COL_FILTERS)) if (!PREFS.visible.includes(key)) removeInlineFilter(key);
  PREFS.widths = {};
  savePrefs();
  renderColModalBody();
  renderTable();
  if (STATE?.save) runQuery();
}

function closeColCtxMenu() {
  const m = document.getElementById("colCtxMenu");
  if (m) m.style.display = "none";
}

function onHeaderContext(e, key) {
  e.preventDefault();
  e.stopPropagation();
  hideTip();
  const col = COL_MAP[key];
  if (!col) return;
  if (e.ctrlKey || e.metaKey) {
    closeColCtxMenu();
    removeMultiSortCol(key);
    return;
  }
  const vcols = visibleCols();
  const visIdx = PREFS.visible.indexOf(key);
  const canDelete = vcols.length > 1;
  const inMultiSort = sortKeys.length > 1 && sortKeys.includes(key);
  const menu = document.getElementById("colCtxMenu");
  const ctxTitle = col.modalLabel ? `${col.modalLabel} (${colLabel(col)})` : colLabel(col);
  menu.innerHTML = `
    <div class="ctx-hdr">${esc(ctxTitle)}</div>
    <button class="ctx-item danger" ${canDelete ? "" : "disabled"} onclick="deleteColQuick('${esc(key)}')">✕ Delete Column</button>
    ${inMultiSort ? `<button class="ctx-item" onclick="closeColCtxMenu(); removeMultiSortCol('${esc(key)}')"><span>− Exclude from Sum Sort</span><span class="muted">Ctrl+RClick</span></button>` : ""}
    <button class="ctx-item" ${visIdx > 0 ? "" : "disabled"} onclick="ctxMoveCol(${visIdx}, -1)">← Move Left</button>
    <button class="ctx-item" ${visIdx >= 0 && visIdx < PREFS.visible.length - 1 ? "" : "disabled"} onclick="ctxMoveCol(${visIdx}, 1)">→ Move Right</button>
    <button class="ctx-item" onclick="closeColCtxMenu(); toggleColModal();">⚙ Edit All Columns...</button>`;
  menu.style.display = "block";
  const r = menu.getBoundingClientRect();
  const left = Math.min(e.clientX, window.innerWidth - r.width - 8);
  const top = Math.min(e.clientY, window.innerHeight - r.height - 8);
  menu.style.left = Math.max(8, left) + "px";
  menu.style.top = Math.max(8, top) + "px";
}

function deleteColQuick(key) {
  closeColCtxMenu();
  if (visibleCols().length <= 1) return;
  toggleCol(key, false);
}

function ctxMoveCol(idx, delta) {
  closeColCtxMenu();
  moveActiveCol(idx, delta);
}

function toggleStrictColGroup(canonId, checked) {
  if (checked) {
    toggleCol("role:" + canonId, true);
    return;
  }
  const g = STRICT_GROUP_BY_MEMBER[canonId];
  if (!g) return;
  const removeKeys = new Set(g.members.map(m => "role:" + m));
  const kept = PREFS.visible.filter(k => !removeKeys.has(k));
  if (!kept.length) return;
  PREFS.visible = kept;
  for (const k of removeKeys) removeInlineFilter(k);
  normalizeVisibleSort();
  savePrefs();
  updateRolePickerBtn();
  if (document.getElementById("selectionPop")?.style.display === "block") renderSelectionList();
  renderColModalBody();
  renderTable();
  if (STATE?.save) runQuery();
}

function toggleCol(key, checked) {
  if (key === "nation" && !checked) closeNationPop();
  if (key === "positions" && !checked && pickerKind === "positions") closeSelectionPop();
  if (checked && !PREFS.visible.includes(key)) PREFS.visible.push(key);
  if (!checked && visibleCols().length > 1) {
    PREFS.visible = PREFS.visible.filter(k => k !== key);
    removeInlineFilter(key);
    normalizeVisibleSort();
  }
  savePrefs();
  if (key.startsWith("role:")) {
    updateRolePickerBtn();
    if (document.getElementById("selectionPop")?.style.display === "block") renderSelectionList();
  }
  renderColModalBody();
  renderTable();
  if (STATE?.save) runQuery();
}

/* Clean GK vs Outfield attribute grouping */
const ATTR_GROUPS_OUTFIELD = {
  "Technical": ["Crossing","Dribbling","Finishing","First Touch","Free Kick Taking","Heading","Long Shots","Long Throws","Marking","Passing","Penalty Taking","Tackling","Technique","Corners"],
  "Mental": ["Aggression","Anticipation","Bravery","Composure","Concentration","Decisions","Determination","Flair","Leadership","Off the Ball","Positioning","Teamwork","Vision","Work Rate"],
  "Physical": ["Acceleration","Agility","Balance","Jumping Reach","Natural Fitness","Pace","Stamina","Strength"],
  "Hidden": ["Pressure","Consistency","Important Matches"],
};
const ATTR_GROUPS_GK = {
  "Goalkeeping": ["Aerial Reach","Command of Area","Communication","Eccentricity","First Touch","Handling","Kicking","One vs One","Passing","Punching","Reflexes","Rushing Out (Tendency)","Throwing"],
  "Mental": ["Aggression","Anticipation","Bravery","Composure","Concentration","Decisions","Determination","Flair","Leadership","Positioning","Teamwork","Vision","Work Rate"],
  "Physical": ["Acceleration","Agility","Balance","Jumping Reach","Natural Fitness","Pace","Stamina","Strength"],
  "Hidden": ["Pressure","Consistency","Important Matches"],
};

function updateActiveRowHighlight() {
  const isOpen = document.getElementById("drawer").classList.contains("open");
  const curUid = isOpen ? ACTIVE_DRAWER_PLAYER?.uid : null;
  document.querySelectorAll("#tbody tr").forEach(tr => {
    tr.classList.toggle("active-row", Number(tr.dataset.uid) === curUid);
  });
}

function closeDrawer() {
  ++drawerVersion;
  ACTIVE_DRAWER_PLAYER = null;
  const img = document.getElementById("drawerFaceImg");
  if (img) img.removeAttribute("src");
  const body = document.getElementById("drawerBody");
  if (body) body.innerHTML = "";
  document.getElementById("drawer").classList.remove("open");
  updateActiveRowHighlight();
}

let copyToastTimer = null;
function showCopyToast(msg) {
  const el = document.getElementById("copyToast");
  if (!el) return;
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(copyToastTimer);
  copyToastTimer = setTimeout(() => { el.style.display = "none"; }, 1300);
}

async function copyTextValue(text) {
  if (!text) return;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      throw new Error("no clipboard");
    }
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  showCopyToast("Copied: " + text);
}

function onPlayerRowClick(e, uid) {
  if (e.button !== 0) return;
  if (window.getSelection && String(window.getSelection()).trim()) return;
  openPlayer(uid);
}

function onPlayerRowContext(e, uid) {
  e.preventDefault();
  e.stopPropagation();
  const row = LAST_RESULT.rows.find(x => x.uid === uid);
  if (row?.name) copyTextValue(row.name);
}

async function openPlayer(uid, forceOpen = false) {
  const drawer = document.getElementById("drawer");
  if (!forceOpen && drawer.classList.contains("open") && ACTIVE_DRAWER_PLAYER?.uid === uid) {
    closeDrawer();
    return;
  }
  const view = document.getElementById("drawerRawToggle").checked ? "raw" : "drawer";
  const version = ++drawerVersion;
  const player = await api("/api/player?uid=" + encodeURIComponent(uid) + "&view=" + view);
  if (version !== drawerVersion) return;
  player.hasRawRoles = view === "raw";
  ACTIVE_DRAWER_PLAYER = player;
  reRenderDrawer();
  drawer.classList.add("open");
  updateActiveRowHighlight();
}

function toggleDrawerRaw() {
  if (!ACTIVE_DRAWER_PLAYER) return;
  if (document.getElementById("drawerRawToggle").checked && !ACTIVE_DRAWER_PLAYER.hasRawRoles) {
    openPlayer(ACTIVE_DRAWER_PLAYER.uid, true);
  } else {
    reRenderDrawer();
  }
}

function refreshDrawerSettings(previousDwrs) {
  if (previousDwrs !== JSON.stringify(STATE?.config?.dwrs) && ACTIVE_DRAWER_PLAYER &&
      document.getElementById("drawer").classList.contains("open")) {
    openPlayer(ACTIVE_DRAWER_PLAYER.uid, true);
  }
}

const STRICT_DRAWER_LABELS = {
  GK: "Goalkeeper", CB: "Centre-Back", "FB/WB": "Full / Wing-Back",
  DM: "Defensive Mid", CM: "Central Mid", WM: "Wide Mid",
  "WM/W": "Wide Mid / Wing", "CM/AM": "Central / Att Mid",
  "AM/W": "AM / Winger", ST: "Striker",
};

function renderStrictPositionsCard(r, natSet) {
  const strictMap = (r.strict_scores && Object.keys(r.strict_scores).length)
    ? r.strict_scores
    : Object.fromEntries(STRICT_ROLE_GROUPS.map(g => [g.displayId, r.all_scores?.[g.id]]).filter(([, v]) => v != null));
  const entries = Object.entries(strictMap).sort((a, b) => b[1] - a[1]);
  if (!entries.length) return "";
  const rowsHtml = entries.map(([posId, val], idx) => {
    const g = STRICT_ROLE_GROUPS.find(x => x.displayId === posId);
    const isNat = g ? g.members.some(m => natSet.has(m)) : false;
    const shortName = STRICT_DRAWER_LABELS[posId] || g?.name || posId;
    const tip = g ? `${g.name} (${g.members.join(", ")})` : posId;
    return `<div class="rline" title="${esc(tip)}"><span class="${isNat ? "nat" : ""}"><span class="strict-rank">${idx + 1}.</span>${esc(posId)} · ${esc(shortName)}</span><strong>${Number(val).toFixed(1)}</strong></div>`;
  }).join("");
  return `<div class="scard strict-pos-card"><h3>Positional Ratings (High → Low) · blue = natural</h3><div class="strict-pos-grid">${rowsHtml}</div></div>`;
}

function reRenderDrawer() {
  const r = ACTIVE_DRAWER_PLAYER;
  if (!r) return;
  const showRaw = document.getElementById("drawerRawToggle").checked;
  const gkSet = new Set(STATE.gk_roles || []);
  const isPureGk = Boolean(r.is_gk);

  document.getElementById("dTitle").innerHTML = `${renderFlags(r.nation_keys)} <span style="margin-left:4px">${esc(r.name)} (${r.age ?? "Age unknown"}, ${esc(r.club)}) — UID ${r.uid}</span>`;
  const natSet = new Set();
  (r.positions ? r.positions.split(", ") : []).forEach(p => ((STATE.pos_roles || {})[p] || []).forEach(role => natSet.add(role)));

  const visibleRoles = Object.entries(r.all_scores || {}).filter(([k]) => {
    if (showRaw) return true;
    return isPureGk ? gkSet.has(k) : !gkSet.has(k);
  });
  const ip = visibleRoles.filter(([k]) => rolePhase(k) === "ip").sort((a,b) => b[1] - a[1]);
  const oop = visibleRoles.filter(([k]) => rolePhase(k) === "oop").sort((a,b) => b[1] - a[1]);
  const roleName = k => (STATE.roles.find(x => x.id === k) || {}).name || k;
  const roleLine = list => list.map(([k, v]) => `<div class="rline"><span class="${natSet.has(k) ? "nat" : ""}">${esc(k)} · ${esc(roleName(k))}</span><strong>${v.toFixed(1)}</strong></div>`).join("");
  const strictCardHtml = renderStrictPositionsCard(r, natSet);

  const extraHtml = Object.keys(r.extra || {}).length
    ? `<div class="scard" style="margin-top:10px"><h3>In-Game Export Fields</h3>${Object.entries(r.extra).map(([k,v]) => `<div class="rline"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join("")}</div>` : "";

  const priv = activePrivacy();
  const hiddenSet = new Set(priv.hide_hidden_attrs || []);
  const caVisible = !priv.hide_ca && r.ca != null;
  const paVisible = !priv.hide_pa && r.pa != null && r.pa !== "";
  const capaPill = (caVisible && paVisible)
    ? `<span class="pill">CA <strong>${r.ca}</strong> / PA <strong>${r.pa}</strong></span>`
    : (caVisible ? `<span class="pill">CA <strong>${r.ca}</strong></span>`
      : (paVisible ? `<span class="pill">PA <strong>${r.pa}</strong></span>` : ""));

  const heroPills = [
    capaPill,
    r.is_masked ? `<span class="pill warn">Attribute Masking</span>` : "",
    r.positions ? `<span class="pill">${esc(r.positions)}</span>` : "",
    r.value_num != null && r.value_num >= 0 ? `<span class="pill">Val ${esc(formatMoney(r.value_num))}</span>` : "",
    r.wage_yr_num > 0 ? `<span class="pill">Wage ${esc(formatMoney(r.wage_yr_num))}/yr</span>` : "",
    r.contract_end_str ? `<span class="pill">Exp ${esc(r.contract_end_str)}</span>` : "",
    r.height_num ? `<span class="pill">${r.height_num} cm</span>` : "",
  ].filter(Boolean).join("");
  const faceUrl = r.has_face ? `/api/face/${encodeURIComponent(r.uid)}` : "";
  const heroHtml = `<div class="drawer-hero">
    ${faceUrl ? `<div class="drawer-face-wrap" id="drawerFaceWrap"><img id="drawerFaceImg" src="${faceUrl}" alt="${esc(r.name)}" decoding="async" onerror="this.parentElement.remove()"></div>` : ""}
    <div class="drawer-hero-meta">
      <div class="drawer-hero-name">${renderFlags(r.nation_keys)} <span>${esc(r.name)}</span></div>
      <div class="drawer-hero-sub">${esc(r.club || "Free Agent")} · Age ${r.age ?? "?"} · UID ${r.uid}</div>
      <div class="drawer-hero-pills">${heroPills}</div>
    </div>
  </div>`;

  const drawerStatVal = (v, invert = false) => {
    if (v == null || v === "") return `<span class="muted">—</span>`;
    if (isMaskedDisplayVal(v)) return `<span class="masked-val">${esc(v)}</span>`;
    return `<strong class="${statClass(v, invert)}">${esc(v)}</strong>`;
  };

  let attrHtml = "";
  if (showRaw) {
    const rawEntries = Object.entries(r.attrs || {}).filter(([k]) => {
      const hk = HIDDEN_NAME_TO_KEY[k];
      return !hk || !hiddenSet.has(hk);
    });
    attrHtml = `<div class="scard"><h3>All Visible Attributes (${rawEntries.length})</h3><div class="grid2">${rawEntries.map(([k,v]) => `<div class="rline"><span>${esc(k)}</span>${drawerStatVal(v, k === "Injury Proneness" || k === "Dirtiness")}</div>`).join("")}</div></div>${(!r.ratings_masked && strictCardHtml) ? `<div style="margin-top:10px">${strictCardHtml}</div>` : ""}`;
  } else {
    const groups = isPureGk ? ATTR_GROUPS_GK : ATTR_GROUPS_OUTFIELD;
    attrHtml = `<div class="grid3" style="margin-top:0">` + Object.entries(groups).map(([title, list]) => {
      const visibleItems = list.filter(name => {
        const hk = HIDDEN_NAME_TO_KEY[name];
        return !hk || !hiddenSet.has(hk);
      });
      const rows = visibleItems.map(name => {
        const v = r.attrs?.[name];
        return `<div class="rline"><span>${esc(name)}</span>${drawerStatVal(v)}</div>`;
      }).join("");
      let extraHidden = "";
      if (title === "Hidden") {
        const extras = [
          ["prof", "Professionalism", r.prof, false],
          ["amb", "Ambition", r.amb, false],
          ["inj", "Injury Proneness", r.inj, true],
        ].filter(([k, , val]) => !hiddenSet.has(k) && val != null);
        extraHidden = extras.map(([, lbl, val, inv]) => `<div class="rline"><span>${esc(lbl)}</span>${drawerStatVal(val, inv)}</div>`).join("");
        if (!rows && !extraHidden) return "";
      }
      return `<div class="scard"><h3>${esc(title)}</h3>${rows}${extraHidden}</div>`;
    }).join("") + (!r.ratings_masked ? strictCardHtml : "") + `</div>`;
  }

  const rolesSectionHtml = r.ratings_masked
    ? `<div class="scard" style="margin-top:10px"><h3>Role Ratings</h3><p class="stg-hint" style="margin:0">Role ratings are hidden for masked players (configurable in <strong>Settings &amp; Formulas → Privacy &amp; Masking</strong>).</p></div>`
    : `<div class="grid2">
      <div class="scard"><h3>In Possession (${ip.length}) · blue = natural</h3>${roleLine(ip)}</div>
      <div class="scard"><h3>Out of Possession (${oop.length}) · blue = natural</h3>${roleLine(oop)}</div>
    </div>`;

  document.getElementById("drawerBody").innerHTML = `
    ${heroHtml}
    ${attrHtml}
    ${r.skills?.length ? `<section class="scard player-skills"><h3>Player special skills</h3><ul>${r.skills.map(s => `<li>${esc(s)}</li>`).join("")}</ul></section>` : ""}
    ${extraHtml}
    ${rolesSectionHtml}`;
}

function rolePhase(id) {
  const found = (STATE.roles || []).find(x => x.id === id);
  return found ? found.phase : "ip";
}

let ACTIVE_SETTINGS_TAB = "formulas";
let ACTIVE_WEIGHTS_SUBMODE = "positions";
let ACTIVE_WEIGHT_GROUP = "ST";
let ACTIVE_ROLE_MOD_ID = "CF-IP";
let DRAFT_CUSTOM_WEIGHTS = {};
let DRAFT_CUSTOM_ROLE_MODS = {};
let ACTIVE_CURVE_POOL = "outfield";
let ACTIVE_CURVE_ATTR = "Pace";
let DRAFT_CUSTOM_CURVES = { outfield: {}, gk: {} };
let CURVE_SVG_BOUND = false;
let CURVE_DRAGGING = false;
let DRAFT_AGE_FACTORS = { ...DEFAULT_AGE_FACTORS };
let DRAFT_POST_PEAK = 0.01;
let uiThemeSaveTimer = null;

function closeSettingsModal() {
  document.getElementById("settingsPanel")?.classList.remove("open");
}

function openPrivacySettings() {
  const panel = document.getElementById("settingsPanel");
  if (!panel) return;
  panel.classList.add("open");
  setSettingsTab("privacy");
}

function toggleSettings() {
  const panel = document.getElementById("settingsPanel");
  if (!panel) return;
  panel.classList.toggle("open");
  if (panel.classList.contains("open")) {
    if (STATE?.weighings) renderWeighingsDropdown(STATE.weighings);
    refreshWeighingsList().catch(() => {});
    if (ACTIVE_SETTINGS_TAB === "weights") renderActiveWeightsView();
    else if (ACTIVE_SETTINGS_TAB === "curves") renderCurvesEditor();
    else if (ACTIVE_SETTINGS_TAB === "devcurve") renderDevAgeCurveGrid();
    else if (ACTIVE_SETTINGS_TAB === "privacy") renderPrivacyTab();
    updateFormulaStatusSummary();
  }
}

function setSettingsTab(tab) {
  ACTIVE_SETTINGS_TAB = tab || "formulas";
  const map = {
    formulas: ["stabFormulas", "spaneFormulas"],
    weights: ["stabWeights", "spaneWeights"],
    curves: ["stabCurves", "spaneCurves"],
    devcurve: ["stabDevCurve", "spaneDevCurve"],
    privacy: ["stabPrivacy", "spanePrivacy"],
    appearance: ["stabAppearance", "spaneAppearance"],
  };
  for (const [k, [tid, pid]] of Object.entries(map)) {
    document.getElementById(tid)?.classList.toggle("active", k === ACTIVE_SETTINGS_TAB);
    document.getElementById(pid)?.classList.toggle("active", k === ACTIVE_SETTINGS_TAB);
  }
  if (ACTIVE_SETTINGS_TAB === "weights") renderActiveWeightsView();
  else if (ACTIVE_SETTINGS_TAB === "curves") renderCurvesEditor();
  else if (ACTIVE_SETTINGS_TAB === "devcurve") renderDevAgeCurveGrid();
  else if (ACTIVE_SETTINGS_TAB === "privacy") renderPrivacyTab();
}

function syncDraftPrivacyFromState() {
  const src = activePrivacy();
  DRAFT_PRIVACY = {
    ...PRIVACY_DEFAULTS,
    ...src,
    hide_hidden_attrs: Array.isArray(src.hide_hidden_attrs) ? src.hide_hidden_attrs.slice() : [],
  };
  renderPrivacyTab();
  updatePrivacyBadge();
}

function countPrivacyRestrictions(p) {
  let n = 0;
  for (const k of ["hide_ca", "hide_pa", "hide_gap", "hide_dev_pct", "hide_proj_ca", "hide_reputation", "exclude_hidden_from_ratings"]) {
    if (p[k]) n++;
  }
  if (p.attribute_masking_mode && p.attribute_masking_mode !== "off") n++;
  if (Array.isArray(p.hide_hidden_attrs) && p.hide_hidden_attrs.length) n += p.hide_hidden_attrs.length;
  return n;
}

function updatePrivacyBadge() {
  const draftCnt = countPrivacyRestrictions(DRAFT_PRIVACY);
  const badge = document.getElementById("privacyActiveBadge");
  if (badge) {
    badge.style.display = draftCnt > 0 ? "" : "none";
    badge.textContent = draftCnt > 0 ? `${draftCnt} Active` : "On";
  }
  const activeP = activePrivacy();
  const activeCnt = countPrivacyRestrictions(activeP);
  const pill = document.getElementById("privacyPill");
  if (pill) {
    pill.style.display = activeCnt > 0 ? "" : "none";
    const parts = [];
    if (activeP.attribute_masking_mode !== "off") parts.push("Masked");
    if (activeP.hide_ca || activeP.hide_pa) parts.push("No CA/PA");
    if ((activeP.hide_hidden_attrs || []).length) parts.push(`${activeP.hide_hidden_attrs.length} Hidden`);
    pill.textContent = parts.length ? `Privacy: ${parts.join(" · ")}` : `Privacy (${activeCnt})`;
  }
}

function renderPrivacyTab() {
  const p = DRAFT_PRIVACY;
  const setChk = (id, v) => { const el = document.getElementById(id); if (el) el.checked = Boolean(v); };
  const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
  setChk("privHideCa", p.hide_ca);
  setChk("privHidePa", p.hide_pa);
  setChk("privHideGap", p.hide_gap);
  setChk("privHideDev", p.hide_dev_pct);
  setChk("privHideProjCa", p.hide_proj_ca);
  setChk("privHideRep", p.hide_reputation);
  setChk("privExcludeHiddenRatings", p.exclude_hidden_from_ratings);
  setVal("privMaskMode", p.attribute_masking_mode || "off");
  setVal("privMaskStyle", p.mask_style || "range_tight");
  setChk("privMaskOwnClub", p.mask_allow_own_club !== false);
  setChk("privMaskHideRatings", p.mask_hide_unscouted_ratings);
  const maskOn = (p.attribute_masking_mode || "off") !== "off";
  for (const id of ["privMaskStyle", "privMaskOwnClub", "privMaskHideRatings"]) {
    const el = document.getElementById(id);
    if (el) el.disabled = !maskOn;
  }
  const grid = document.getElementById("privHiddenAttrsGrid");
  if (grid) {
    const hSet = new Set(p.hide_hidden_attrs || []);
    grid.innerHTML = PRIVACY_HIDDEN_ATTR_META.map(item => {
      const checked = hSet.has(item.key);
      return `<label class="privacy-chk ${checked ? "checked" : ""}">
        <span>${esc(item.name)} <small>(${esc(item.cat)})</small></span>
        <input type="checkbox" ${checked ? "checked" : ""} onchange="togglePrivacyHiddenAttr('${esc(item.key)}', this.checked)">
      </label>`;
    }).join("");
  }
  updatePrivacyBadge();
}

function onPrivacyControlChange() {
  const getChk = id => Boolean(document.getElementById(id)?.checked);
  const getVal = (id, def) => document.getElementById(id)?.value || def;
  DRAFT_PRIVACY.hide_ca = getChk("privHideCa");
  DRAFT_PRIVACY.hide_pa = getChk("privHidePa");
  DRAFT_PRIVACY.hide_gap = getChk("privHideGap");
  DRAFT_PRIVACY.hide_dev_pct = getChk("privHideDev");
  DRAFT_PRIVACY.hide_proj_ca = getChk("privHideProjCa");
  DRAFT_PRIVACY.hide_reputation = getChk("privHideRep");
  DRAFT_PRIVACY.exclude_hidden_from_ratings = getChk("privExcludeHiddenRatings");
  DRAFT_PRIVACY.attribute_masking_mode = getVal("privMaskMode", "off");
  DRAFT_PRIVACY.mask_style = getVal("privMaskStyle", "range_tight");
  DRAFT_PRIVACY.mask_allow_own_club = getChk("privMaskOwnClub");
  DRAFT_PRIVACY.mask_hide_unscouted_ratings = getChk("privMaskHideRatings");
  if (DRAFT_PRIVACY.exclude_hidden_from_ratings) {
    const hidEl = document.getElementById("cfgHidden");
    if (hidEl) hidEl.checked = false;
  }
  renderPrivacyTab();
}

function togglePrivacyHiddenAttr(key, hide) {
  const cur = new Set(DRAFT_PRIVACY.hide_hidden_attrs || []);
  if (hide) cur.add(key);
  else cur.delete(key);
  DRAFT_PRIVACY.hide_hidden_attrs = PRIVACY_HIDDEN_ATTR_META.map(x => x.key).filter(k => cur.has(k));
  renderPrivacyTab();
}

function setPrivacyHiddenAttrsPreset(mode) {
  if (mode === "all") {
    DRAFT_PRIVACY.hide_hidden_attrs = PRIVACY_HIDDEN_ATTR_META.map(x => x.key);
  } else if (mode === "match") {
    DRAFT_PRIVACY.hide_hidden_attrs = PRIVACY_HIDDEN_ATTR_META.filter(x => x.matchGrowth).map(x => x.key);
  } else {
    DRAFT_PRIVACY.hide_hidden_attrs = [];
  }
  renderPrivacyTab();
}

function applyPrivacyPreset(preset) {
  if (preset === "full") {
    DRAFT_PRIVACY = { ...PRIVACY_DEFAULTS, hide_hidden_attrs: [] };
  } else if (preset === "no_capa") {
    DRAFT_PRIVACY = {
      ...PRIVACY_DEFAULTS,
      hide_ca: true, hide_pa: true, hide_gap: true, hide_dev_pct: true, hide_proj_ca: true,
      hide_hidden_attrs: [],
    };
  } else if (preset === "no_hidden") {
    DRAFT_PRIVACY = {
      ...PRIVACY_DEFAULTS,
      hide_ca: true, hide_pa: true, hide_gap: true, hide_dev_pct: true, hide_proj_ca: true,
      hide_reputation: true,
      hide_hidden_attrs: PRIVACY_HIDDEN_ATTR_META.map(x => x.key),
      exclude_hidden_from_ratings: true,
    };
    const hidEl = document.getElementById("cfgHidden");
    if (hidEl) hidEl.checked = false;
  } else if (preset === "realistic") {
    DRAFT_PRIVACY = {
      ...PRIVACY_DEFAULTS,
      hide_ca: true, hide_pa: true, hide_gap: true, hide_dev_pct: true, hide_proj_ca: true,
      hide_reputation: true,
      hide_hidden_attrs: PRIVACY_HIDDEN_ATTR_META.map(x => x.key),
      exclude_hidden_from_ratings: true,
      attribute_masking_mode: "band_ranges",
      mask_style: "range_tight",
      mask_allow_own_club: true,
      mask_hide_unscouted_ratings: false,
    };
    const hidEl = document.getElementById("cfgHidden");
    if (hidEl) hidEl.checked = false;
  }
  renderPrivacyTab();
}

function syncDraftWeightsFromState() {
  const raw = STATE?.config?.dwrs?.custom_weights;
  DRAFT_CUSTOM_WEIGHTS = raw && typeof raw === "object" ? JSON.parse(JSON.stringify(raw)) : {};
  updateCustomWeightBadge();
  if (ACTIVE_SETTINGS_TAB === "weights" && ACTIVE_WEIGHTS_SUBMODE === "positions") renderWeightEditor();
}

function syncDraftRoleModsFromState() {
  const raw = STATE?.config?.dwrs?.custom_role_mods;
  DRAFT_CUSTOM_ROLE_MODS = raw && typeof raw === "object" ? JSON.parse(JSON.stringify(raw)) : {};
  updateCustomWeightBadge();
  if (ACTIVE_SETTINGS_TAB === "weights" && ACTIVE_WEIGHTS_SUBMODE === "roles") renderRoleModsEditor();
}

function syncDraftCurvesFromState() {
  const raw = STATE?.config?.dwrs?.custom_curves;
  DRAFT_CUSTOM_CURVES = {
    outfield: (raw && typeof raw.outfield === "object") ? JSON.parse(JSON.stringify(raw.outfield)) : {},
    gk: (raw && typeof raw.gk === "object") ? JSON.parse(JSON.stringify(raw.gk)) : {},
  };
  updateCustomCurveBadge();
  if (ACTIVE_SETTINGS_TAB === "curves") renderCurvesEditor();
}

function updateCustomWeightBadge() {
  const badge = document.getElementById("customWeightBadge");
  if (!badge) return;
  const posCnt = Object.values(DRAFT_CUSTOM_WEIGHTS).reduce((s, g) => s + Object.keys(g || {}).length, 0);
  const roleCnt = Object.values(DRAFT_CUSTOM_ROLE_MODS).reduce((s, g) => s + Object.keys(g || {}).length, 0);
  const count = posCnt + roleCnt;
  badge.style.display = count > 0 ? "" : "none";
  badge.textContent = count > 0 ? `${count} Edited` : "Custom";
  updateFormulaStatusSummary();
}

function updateCustomCurveBadge() {
  const badge = document.getElementById("customCurveBadge");
  if (!badge) return;
  const count = Object.keys(DRAFT_CUSTOM_CURVES.outfield || {}).length + Object.keys(DRAFT_CUSTOM_CURVES.gk || {}).length;
  badge.style.display = count > 0 ? "" : "none";
  badge.textContent = count > 0 ? `${count} Edited` : "Custom";
  updateFormulaStatusSummary();
}

function setWeightsSubmode(mode) {
  ACTIVE_WEIGHTS_SUBMODE = mode === "roles" ? "roles" : "positions";
  document.getElementById("btnWeModePos")?.classList.toggle("active", ACTIVE_WEIGHTS_SUBMODE === "positions");
  document.getElementById("btnWeModeRoles")?.classList.toggle("active", ACTIVE_WEIGHTS_SUBMODE === "roles");
  const posWrap = document.getElementById("wePositionsWrap");
  const roleWrap = document.getElementById("weRolesWrap");
  if (posWrap) posWrap.hidden = ACTIVE_WEIGHTS_SUBMODE !== "positions";
  if (roleWrap) roleWrap.hidden = ACTIVE_WEIGHTS_SUBMODE !== "roles";
  renderActiveWeightsView();
}

function renderActiveWeightsView() {
  if (ACTIVE_WEIGHTS_SUBMODE === "roles") renderRoleModsEditor();
  else renderWeightEditor();
}

function selectWeightGroup(groupId) {
  ACTIVE_WEIGHT_GROUP = groupId;
  renderWeightEditor();
}

function renderWeightEditor() {
  const meta = STATE?.position_weights;
  if (!meta?.groups?.length) return;
  if (!meta.groups.some(g => g.id === ACTIVE_WEIGHT_GROUP)) ACTIVE_WEIGHT_GROUP = meta.groups[0].id;
  const pillsEl = document.getElementById("wePosPills");
  if (pillsEl) {
    pillsEl.innerHTML = meta.groups.map(g => {
      const mod = Object.keys(DRAFT_CUSTOM_WEIGHTS[g.id] || {}).length > 0;
      const active = g.id === ACTIVE_WEIGHT_GROUP;
      return `<button type="button" class="we-pos-pill ${active ? "active" : ""} ${mod ? "modified" : ""}" onclick="selectWeightGroup('${esc(g.id)}')" title="${esc(g.label)}">${esc(g.id)}</button>`;
    }).join("");
  }
  renderWeightEditorGrid();
}

function posSliderBg(val, maxVal) {
  const pct = maxVal > 0 ? Math.max(0, Math.min(100, (val / maxVal) * 100)) : 0;
  return `linear-gradient(to right, var(--accent) 0%, var(--accent) ${pct.toFixed(1)}%, var(--bg) ${pct.toFixed(1)}%, var(--bg) 100%)`;
}

function roleTiltSliderBg(val) {
  const clamped = Math.max(-2, Math.min(2, Number(val) || 0));
  const pct = ((clamped + 2) / 4) * 100;
  if (clamped > 1e-4) {
    return `linear-gradient(to right, var(--bg) 0%, var(--bg) 50%, var(--good) 50%, var(--good) ${pct.toFixed(1)}%, var(--bg) ${pct.toFixed(1)}%, var(--bg) 100%)`;
  }
  if (clamped < -1e-4) {
    return `linear-gradient(to right, var(--bg) 0%, var(--bg) ${pct.toFixed(1)}%, var(--bad) ${pct.toFixed(1)}%, var(--bad) 50%, var(--bg) 50%, var(--bg) 100%)`;
  }
  return `var(--bg)`;
}

function renderWeightEditorGrid() {
  const meta = STATE?.position_weights;
  const grid = document.getElementById("weGrid");
  const sumEl = document.getElementById("weSummary");
  if (!meta?.groups?.length || !grid) return;
  const grp = meta.groups.find(g => g.id === ACTIVE_WEIGHT_GROUP) || meta.groups[0];
  const allAttrs = grp.is_gk ? meta.gk_attrs : meta.outfield_attrs;
  const overrides = DRAFT_CUSTOM_WEIGHTS[grp.id] || {};
  const q = (document.getElementById("weAttrSearch")?.value || "").trim().toLowerCase();
  const showZero = Boolean(document.getElementById("weShowAllAttrs")?.checked);

  const effMap = {};
  let totalW = 0;
  let maxW = 0;
  for (const attr of allAttrs) {
    const val = (attr in overrides) ? Number(overrides[attr]) : Number(grp.defaults[attr] || 0);
    effMap[attr] = Number.isFinite(val) && val > 0 ? val : 0;
    totalW += effMap[attr];
    if (effMap[attr] > maxW) maxW = effMap[attr];
  }
  const sliderMax = Math.max(150, Math.ceil((maxW * 1.15) / 10) * 10);

  const rows = allAttrs
    .map(attr => {
      const defVal = Number(grp.defaults[attr] || 0);
      const curVal = effMap[attr];
      const changed = (attr in overrides) && Math.abs(curVal - defVal) > 1e-4;
      return { attr, defVal, curVal, changed };
    })
    .filter(item => (!q || item.attr.toLowerCase().includes(q)) && (showZero || item.curVal > 0 || item.defVal > 0 || item.changed))
    .sort((a, b) => (b.curVal - a.curVal) || a.attr.localeCompare(b.attr));

  if (sumEl) {
    const editedCnt = Object.keys(overrides).length;
    sumEl.innerHTML = `<strong>${esc(grp.id)} · ${esc(grp.label)}</strong> — Total weight: <strong>${totalW.toFixed(1)}</strong> · ${editedCnt ? `<strong>${editedCnt}</strong> custom override(s)` : "Default FM27 weights"} (click <strong>Save &amp; Apply</strong> below to recalculate).`;
  }

  grid.innerHTML = rows.map(item => {
    const pct = totalW > 0 ? ((item.curVal / totalW) * 100).toFixed(1) + "%" : "0.0%";
    const cls = `we-item ${item.changed ? "changed" : ""} ${item.curVal <= 0 ? "zero" : ""}`;
    const safeGrp = esc(grp.id).replace(/'/g, "\\'");
    const safeAttr = esc(item.attr).replace(/'/g, "\\'");
    const itemMax = Math.max(sliderMax, Math.ceil(item.curVal / 10) * 10);
    return `<div class="${cls}" title="${esc(item.attr)} · Default: ${item.defVal.toFixed(2)}">
      <div class="we-item-top">
        <span class="we-name">${esc(item.attr)}</span>
        <span class="we-meta">${pct} · def ${item.defVal.toFixed(1)}</span>
        <input class="we-num-input" type="number" step="0.5" min="0" max="500" value="${Number(item.curVal.toFixed(2))}" onchange="onWeightInputChange('${safeGrp}', '${safeAttr}', this.value)">
        ${item.changed ? `<button type="button" class="we-reset-one" title="Reset ${esc(item.attr)} to ${item.defVal.toFixed(2)}" onclick="resetSinglePositionWeight('${safeGrp}', '${safeAttr}')">↺</button>` : ""}
      </div>
      <div class="we-slider-wrap">
        <input class="we-slider" type="range" min="0" max="${itemMax}" step="0.5" value="${Number(item.curVal.toFixed(2))}"
          style="background:${posSliderBg(item.curVal, itemMax)}"
          oninput="onWeightSliderInput('${safeGrp}', '${safeAttr}', this.value, this)"
          onchange="renderWeightEditor()">
      </div>
    </div>`;
  }).join("");
}

function _applyDraftPosWeight(groupId, attr, num) {
  const grp = (STATE?.position_weights?.groups || []).find(g => g.id === groupId);
  const defVal = Number(grp?.defaults?.[attr] || 0);
  if (!DRAFT_CUSTOM_WEIGHTS[groupId]) DRAFT_CUSTOM_WEIGHTS[groupId] = {};
  const changed = Math.abs(num - defVal) > 1e-4;
  if (!changed) {
    delete DRAFT_CUSTOM_WEIGHTS[groupId][attr];
    if (!Object.keys(DRAFT_CUSTOM_WEIGHTS[groupId]).length) delete DRAFT_CUSTOM_WEIGHTS[groupId];
  } else {
    DRAFT_CUSTOM_WEIGHTS[groupId][attr] = Math.round(num * 1000) / 1000;
  }
  updateCustomWeightBadge();
  return { defVal, changed };
}

function onWeightSliderInput(groupId, attr, rawVal, sliderEl) {
  const num = Number(rawVal);
  if (!Number.isFinite(num) || num < 0) return;
  const { changed } = _applyDraftPosWeight(groupId, attr, num);
  const card = sliderEl.closest(".we-item");
  const maxVal = Number(sliderEl.max) || 150;
  sliderEl.style.background = posSliderBg(num, maxVal);
  if (card) {
    const numInp = card.querySelector(".we-num-input");
    if (numInp) numInp.value = Number(num.toFixed(2));
    card.classList.toggle("changed", changed);
    card.classList.toggle("zero", num <= 0);
  }
}

function onWeightInputChange(groupId, attr, rawVal) {
  const num = Number(rawVal);
  if (!Number.isFinite(num) || num < 0) return;
  _applyDraftPosWeight(groupId, attr, num);
  renderWeightEditor();
}

function resetSinglePositionWeight(groupId, attr) {
  if (DRAFT_CUSTOM_WEIGHTS[groupId]) {
    delete DRAFT_CUSTOM_WEIGHTS[groupId][attr];
    if (!Object.keys(DRAFT_CUSTOM_WEIGHTS[groupId]).length) delete DRAFT_CUSTOM_WEIGHTS[groupId];
  }
  updateCustomWeightBadge();
  renderWeightEditor();
}

const POS_GROUP_ORDER = [
  ["GK", "Goalkeeper"],
  ["CB", "Centre-Back"],
  ["FB/WB", "Full / Wing-Back"],
  ["DM", "Defensive Mid"],
  ["CM", "Central Mid"],
  ["WM", "Wide Mid"],
  ["WM/W", "Wide Mid / Wing"],
  ["CM/AM", "Central / Att Mid"],
  ["AM/W", "AM / Winger"],
  ["ST", "Striker"],
];

function renderRoleModsEditor() {
  renderRoleModsSelector();
  renderRoleModsGrid();
}

function renderRoleModsSelector() {
  const meta = STATE?.role_mods;
  const sel = document.getElementById("weRoleSelect");
  if (!meta?.roles?.length || !sel) return;
  const q = (document.getElementById("weRoleSearch")?.value || "").trim().toLowerCase();
  const posMeta = STATE?.position_weights?.groups || [];
  const labelMap = Object.fromEntries(POS_GROUP_ORDER);
  for (const g of posMeta) labelMap[g.id] = g.label;

  const filtered = meta.roles.filter(r =>
    !q || r.id.toLowerCase().includes(q) || r.name.toLowerCase().includes(q) ||
    String(r.stratum || "").toLowerCase().includes(q) ||
    String(labelMap[r.stratum] || "").toLowerCase().includes(q) ||
    String(r.phase || "").toLowerCase().includes(q)
  );
  const list = filtered.length ? filtered : meta.roles;

  const buckets = new Map();
  for (const [gid] of POS_GROUP_ORDER) buckets.set(gid, []);
  for (const r of list) {
    const key = r.stratum || "Other";
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(r);
  }

  const orderedFlat = [];
  let html = "";
  for (const [gid, roles] of buckets.entries()) {
    if (!roles.length) continue;
    roles.sort((a, b) =>
      ((a.phase === "ip" ? 0 : 1) - (b.phase === "ip" ? 0 : 1)) ||
      a.name.localeCompare(b.name) ||
      a.id.localeCompare(b.id)
    );
    orderedFlat.push(...roles);
    const grpLabel = labelMap[gid] ? `${gid} — ${labelMap[gid]}` : gid;
    const opts = roles.map(r => {
      const editedCnt = Object.keys(DRAFT_CUSTOM_ROLE_MODS[r.id] || {}).length;
      const phaseTxt = r.phase === "oop" ? "OOP" : "IP";
      const mark = editedCnt > 0 ? ` ★ (${editedCnt} edited)` : "";
      return `<option value="${esc(r.id)}">${esc(r.id)} · ${esc(r.name)} (${phaseTxt})${mark}</option>`;
    }).join("");
    html += `<optgroup label="${esc(grpLabel)}">${opts}</optgroup>`;
  }

  if (!orderedFlat.some(r => r.id === ACTIVE_ROLE_MOD_ID) && orderedFlat.length) {
    ACTIVE_ROLE_MOD_ID = orderedFlat[0].id;
  }
  sel.innerHTML = html;
  sel.value = ACTIVE_ROLE_MOD_ID;
}

function selectRoleModTarget(roleId) {
  ACTIVE_ROLE_MOD_ID = roleId;
  renderRoleModsGrid();
}

function renderRoleModsGrid() {
  const meta = STATE?.role_mods;
  const grid = document.getElementById("weRoleGrid");
  const sumEl = document.getElementById("weRoleSummary");
  if (!meta?.roles?.length || !grid) return;
  const roleObj = meta.roles.find(r => r.id === ACTIVE_ROLE_MOD_ID) || meta.roles[0];
  if (!roleObj) return;
  ACTIVE_ROLE_MOD_ID = roleObj.id;
  const allAttrs = roleObj.is_gk ? meta.gk_attrs : meta.outfield_attrs;
  const overrides = DRAFT_CUSTOM_ROLE_MODS[roleObj.id] || {};
  const q = (document.getElementById("weAttrSearch")?.value || "").trim().toLowerCase();
  const showZero = Boolean(document.getElementById("weShowAllAttrs")?.checked);

  const rows = allAttrs
    .map(attr => {
      const defVal = Number(roleObj.defaults?.[attr] || 0);
      const curVal = (attr in overrides) ? Number(overrides[attr]) : defVal;
      const changed = (attr in overrides) && Math.abs(curVal - defVal) > 1e-4;
      return { attr, defVal, curVal, changed };
    })
    .filter(item => (!q || item.attr.toLowerCase().includes(q)) && (showZero || Math.abs(item.curVal) > 1e-4 || Math.abs(item.defVal) > 1e-4 || item.changed))
    .sort((a, b) => (Math.abs(b.curVal) - Math.abs(a.curVal)) || (b.curVal - a.curVal) || a.attr.localeCompare(b.attr));

  if (sumEl) {
    const editedCnt = Object.keys(overrides).length;
    const phaseTxt = roleObj.phase === "oop" ? "Out of Possession" : "In Possession";
    sumEl.innerHTML = `<strong>${esc(roleObj.id)} · ${esc(roleObj.name)}</strong> (Base Position: <strong>${esc(roleObj.stratum)}</strong> · ${phaseTxt}) — ${editedCnt ? `<strong>${editedCnt}</strong> custom role tilt(s)` : "Default FM27 role tilts"}. Drag the slider or type a value (<code>-2.0</code> to <code>+2.0</code>). Check <strong>Show 0-weighted</strong> to add tilts to any attribute.`;
  }

  const fmtMod = v => (v > 0 ? "+" : "") + v.toFixed(2);
  grid.innerHTML = rows.map(item => {
    const signCls = item.curVal > 1e-4 ? "pos" : (item.curVal < -1e-4 ? "neg" : "");
    const cls = `we-item ${item.changed ? "changed" : ""} ${Math.abs(item.curVal) < 1e-4 ? "zero" : ""}`;
    const safeRole = esc(roleObj.id).replace(/'/g, "\\'");
    const safeAttr = esc(item.attr).replace(/'/g, "\\'");
    return `<div class="${cls}" title="${esc(item.attr)} · Default tilt: ${fmtMod(item.defVal)}">
      <div class="we-item-top">
        <span class="we-name">${esc(item.attr)}</span>
        <span class="we-meta">def ${fmtMod(item.defVal)}</span>
        <input class="we-num-input" type="number" step="0.05" min="-2" max="2" value="${Number(item.curVal.toFixed(3))}" onchange="onRoleModInputChange('${safeRole}', '${safeAttr}', this.value)">
        ${item.changed ? `<button type="button" class="we-reset-one" title="Reset ${esc(item.attr)} tilt to ${fmtMod(item.defVal)}" onclick="resetSingleRoleMod('${safeRole}', '${safeAttr}')">↺</button>` : ""}
      </div>
      <div class="we-slider-wrap">
        <span class="we-zero-tick" aria-hidden="true"></span>
        <input class="we-slider ${signCls}" type="range" min="-2" max="2" step="0.05" value="${Number(item.curVal.toFixed(2))}"
          style="background:${roleTiltSliderBg(item.curVal)}"
          oninput="onRoleModSliderInput('${safeRole}', '${safeAttr}', this.value, this)"
          onchange="renderRoleModsEditor()">
      </div>
    </div>`;
  }).join("");
}

function _applyDraftRoleMod(roleId, attr, rawVal) {
  const num = Number(rawVal);
  if (!Number.isFinite(num)) return null;
  const clamped = Math.max(-2.0, Math.min(2.0, Math.round(num * 1000) / 1000));
  const roleObj = (STATE?.role_mods?.roles || []).find(r => r.id === roleId);
  const defVal = Number(roleObj?.defaults?.[attr] || 0);
  if (!DRAFT_CUSTOM_ROLE_MODS[roleId]) DRAFT_CUSTOM_ROLE_MODS[roleId] = {};
  const changed = Math.abs(clamped - defVal) > 1e-4;
  if (!changed) {
    delete DRAFT_CUSTOM_ROLE_MODS[roleId][attr];
    if (!Object.keys(DRAFT_CUSTOM_ROLE_MODS[roleId]).length) delete DRAFT_CUSTOM_ROLE_MODS[roleId];
  } else {
    DRAFT_CUSTOM_ROLE_MODS[roleId][attr] = clamped;
  }
  updateCustomWeightBadge();
  return { clamped, changed };
}

function onRoleModSliderInput(roleId, attr, rawVal, sliderEl) {
  const res = _applyDraftRoleMod(roleId, attr, rawVal);
  if (!res) return;
  const { clamped, changed } = res;
  sliderEl.style.background = roleTiltSliderBg(clamped);
  sliderEl.classList.toggle("pos", clamped > 1e-4);
  sliderEl.classList.toggle("neg", clamped < -1e-4);
  const card = sliderEl.closest(".we-item");
  if (card) {
    const numInp = card.querySelector(".we-num-input");
    if (numInp) numInp.value = Number(clamped.toFixed(2));
    card.classList.toggle("changed", changed);
    card.classList.toggle("zero", Math.abs(clamped) < 1e-4);
  }
}

function onRoleModInputChange(roleId, attr, rawVal) {
  if (!_applyDraftRoleMod(roleId, attr, rawVal)) return;
  renderRoleModsEditor();
}

function resetSingleRoleMod(roleId, attr) {
  if (DRAFT_CUSTOM_ROLE_MODS[roleId]) {
    delete DRAFT_CUSTOM_ROLE_MODS[roleId][attr];
    if (!Object.keys(DRAFT_CUSTOM_ROLE_MODS[roleId]).length) delete DRAFT_CUSTOM_ROLE_MODS[roleId];
  }
  updateCustomWeightBadge();
  renderRoleModsEditor();
}

function resetCurrentWeightTarget() {
  if (ACTIVE_WEIGHTS_SUBMODE === "roles") {
    delete DRAFT_CUSTOM_ROLE_MODS[ACTIVE_ROLE_MOD_ID];
  } else {
    delete DRAFT_CUSTOM_WEIGHTS[ACTIVE_WEIGHT_GROUP];
  }
  updateCustomWeightBadge();
  renderActiveWeightsView();
}

function resetAllWeightTargets() {
  if (ACTIVE_WEIGHTS_SUBMODE === "roles") {
    DRAFT_CUSTOM_ROLE_MODS = {};
  } else {
    DRAFT_CUSTOM_WEIGHTS = {};
  }
  updateCustomWeightBadge();
  renderActiveWeightsView();
}

/* Interactive 1 -> 20 Attribute Response Curves Editor */
function getCurveDefault(pool, attr) {
  const def = STATE?.attribute_curves?.[pool]?.defaults?.[attr];
  if (Array.isArray(def) && def.length === 20) return def.map(Number);
  return Array.from({ length: 20 }, (_, i) => Number((i / 19).toFixed(4)));
}

function getCurveActive(pool, attr) {
  const custom = DRAFT_CUSTOM_CURVES?.[pool]?.[attr];
  if (Array.isArray(custom) && custom.length === 20) return custom.map(Number);
  return getCurveDefault(pool, attr);
}

function setDraftCurvePoints(pool, attr, pts, { rebuildInputs = true } = {}) {
  const clean = pts.slice(0, 20).map(v => {
    const n = Number(v);
    return Math.round(Math.max(0, Math.min(1, Number.isFinite(n) ? n : 0)) * 10000) / 10000;
  });
  const def = getCurveDefault(pool, attr);
  const sameAsDef = clean.every((v, i) => Math.abs(v - def[i]) <= 1e-4);
  if (!DRAFT_CUSTOM_CURVES[pool]) DRAFT_CUSTOM_CURVES[pool] = {};
  if (sameAsDef) delete DRAFT_CUSTOM_CURVES[pool][attr];
  else DRAFT_CUSTOM_CURVES[pool][attr] = clean;
  updateCustomCurveBadge();
  renderCurveAttrList();
  renderCurveSvg();
  if (rebuildInputs) {
    renderCurvePointsGrid();
  } else {
    for (let i = 0; i < 20; i++) {
      const inp = document.getElementById(`curvePt_${i}`);
      if (inp && document.activeElement !== inp) inp.value = clean[i].toFixed(3);
    }
  }
}

function setCurvePool(pool) {
  ACTIVE_CURVE_POOL = pool === "gk" ? "gk" : "outfield";
  document.getElementById("btnCurvePoolOut")?.classList.toggle("active", ACTIVE_CURVE_POOL === "outfield");
  document.getElementById("btnCurvePoolGk")?.classList.toggle("active", ACTIVE_CURVE_POOL === "gk");
  const attrs = STATE?.attribute_curves?.[ACTIVE_CURVE_POOL]?.attrs || [];
  if (attrs.length && !attrs.includes(ACTIVE_CURVE_ATTR)) ACTIVE_CURVE_ATTR = attrs[0];
  renderCurvesEditor();
}

function selectCurveAttr(attr) {
  ACTIVE_CURVE_ATTR = attr;
  renderCurvesEditor();
}

function renderCurveAttrList() {
  const listEl = document.getElementById("curveAttrList");
  const poolMeta = STATE?.attribute_curves?.[ACTIVE_CURVE_POOL];
  if (!listEl || !poolMeta?.attrs?.length) return;
  if (!poolMeta.attrs.includes(ACTIVE_CURVE_ATTR)) ACTIVE_CURVE_ATTR = poolMeta.attrs[0];
  const q = (document.getElementById("curveAttrSearch")?.value || "").trim().toLowerCase();
  const overrides = DRAFT_CUSTOM_CURVES?.[ACTIVE_CURVE_POOL] || {};
  const attrs = poolMeta.attrs.filter(a => !q || a.toLowerCase().includes(q));
  listEl.innerHTML = attrs.map(attr => {
    const active = attr === ACTIVE_CURVE_ATTR;
    const mod = Boolean(overrides[attr]);
    const safeAttr = esc(attr).replace(/'/g, "\\'");
    return `<button type="button" class="curve-attr-btn ${active ? "active" : ""}" onclick="selectCurveAttr('${safeAttr}')">
      <span>${esc(attr)}</span>${mod ? `<span class="curve-mod-dot" title="Customized"></span>` : ""}
    </button>`;
  }).join("");
}

function renderCurvesEditor() {
  const poolMeta = STATE?.attribute_curves?.[ACTIVE_CURVE_POOL];
  if (!poolMeta?.attrs?.length) return;
  if (!poolMeta.attrs.includes(ACTIVE_CURVE_ATTR)) ACTIVE_CURVE_ATTR = poolMeta.attrs[0];
  renderCurveAttrList();
  const isCustom = Boolean(DRAFT_CUSTOM_CURVES?.[ACTIVE_CURVE_POOL]?.[ACTIVE_CURVE_ATTR]);
  const poolLbl = ACTIVE_CURVE_POOL === "gk" ? "Goalkeeper" : "Outfield";
  const titleEl = document.getElementById("curveTitle");
  const subEl = document.getElementById("curveSubtitle");
  if (titleEl) titleEl.textContent = `${ACTIVE_CURVE_ATTR} · ${poolLbl} Response Curve (1 → 20)`;
  if (subEl) subEl.textContent = isCustom
    ? "Custom response curve active (click or drag points on the chart, or edit values 1–20 directly)."
    : "FM27 empirical default curve (click or drag any point on the chart to customize).";
  renderCurveSvg();
  renderCurvePointsGrid();
  bindCurveSvgDrag();
}

const CURVE_PAD = { l: 42, r: 16, t: 18, b: 28, w: 640, h: 215 };

function curveIdxToX(i) {
  const plotW = CURVE_PAD.w - CURVE_PAD.l - CURVE_PAD.r;
  return CURVE_PAD.l + (i / 19) * plotW;
}

function curveValToY(v) {
  const plotH = CURVE_PAD.h - CURVE_PAD.t - CURVE_PAD.b;
  return CURVE_PAD.t + (1 - Math.max(0, Math.min(1, v))) * plotH;
}

function renderCurveSvg() {
  const svg = document.getElementById("curveSvg");
  if (!svg) return;
  const defPts = getCurveDefault(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR);
  const actPts = getCurveActive(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR);
  const { l, r, t, b, w, h } = CURVE_PAD;

  let gridHtml = "";
  for (const frac of [0, 0.25, 0.5, 0.75, 1]) {
    const y = curveValToY(frac).toFixed(1);
    gridHtml += `<line x1="${l}" y1="${y}" x2="${w - r}" y2="${y}" stroke="rgba(148,163,184,.18)" stroke-width="1"/>`;
    gridHtml += `<text x="${l - 7}" y="${Number(y) + 4}" text-anchor="end" fill="#8b949e" font-size="10.5">${Math.round(frac * 100)}%</text>`;
  }
  for (let i = 0; i < 20; i++) {
    const x = curveIdxToX(i).toFixed(1);
    if (i === 0 || i === 4 || i === 9 || i === 14 || i === 19) {
      gridHtml += `<line x1="${x}" y1="${t}" x2="${x}" y2="${h - b}" stroke="rgba(148,163,184,.12)" stroke-width="1"/>`;
    }
    gridHtml += `<text x="${x}" y="${h - 8}" text-anchor="middle" fill="#8b949e" font-size="10.5">${i + 1}</text>`;
  }

  const defPoly = defPts.map((v, i) => `${curveIdxToX(i).toFixed(1)},${curveValToY(v).toFixed(1)}`).join(" ");
  const actCoords = actPts.map((v, i) => [curveIdxToX(i), curveValToY(v)]);
  const actPoly = actCoords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const baseY = (h - b).toFixed(1);
  const areaPath = `M ${actCoords[0][0].toFixed(1)},${baseY} L ${actCoords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" L ")} L ${actCoords[19][0].toFixed(1)},${baseY} Z`;

  const dotsHtml = actCoords.map(([x, y], i) => {
    const diff = Math.abs(actPts[i] - defPts[i]) > 1e-4;
    const fill = diff ? "#f0a732" : "#58a6ff";
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="5" fill="${fill}" stroke="#0b0e13" stroke-width="1.5"><title>Attr ${i + 1}: ${(actPts[i] * 100).toFixed(1)}% (default ${(defPts[i] * 100).toFixed(1)}%)</title></circle>`;
  }).join("");

  svg.innerHTML = `${gridHtml}
    <path d="${areaPath}" fill="rgba(88,166,255,.12)"/>
    <polyline points="${defPoly}" fill="none" stroke="#8b949e" stroke-width="1.8" stroke-dasharray="5,4"/>
    <polyline points="${actPoly}" fill="none" stroke="var(--accent, #58a6ff)" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round"/>
    ${dotsHtml}`;
}

function updateCurveFromPointer(evt) {
  const svg = document.getElementById("curveSvg");
  if (!svg) return;
  const rect = svg.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const sx = ((evt.clientX - rect.left) / rect.width) * CURVE_PAD.w;
  const sy = ((evt.clientY - rect.top) / rect.height) * CURVE_PAD.h;
  const plotW = CURVE_PAD.w - CURVE_PAD.l - CURVE_PAD.r;
  const plotH = CURVE_PAD.h - CURVE_PAD.t - CURVE_PAD.b;
  const idx = Math.max(0, Math.min(19, Math.round(((sx - CURVE_PAD.l) / plotW) * 19)));
  const rawY = 1 - (sy - CURVE_PAD.t) / plotH;
  const val = Math.round(Math.max(0, Math.min(1, rawY)) * 100) / 100;
  const pts = getCurveActive(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR);
  if (Math.abs(pts[idx] - val) < 1e-5) return;
  pts[idx] = val;
  setDraftCurvePoints(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR, pts, { rebuildInputs: false });
}

function bindCurveSvgDrag() {
  if (CURVE_SVG_BOUND) return;
  const svg = document.getElementById("curveSvg");
  if (!svg) return;
  CURVE_SVG_BOUND = true;
  svg.addEventListener("pointerdown", evt => {
    if (evt.button !== 0) return;
    CURVE_DRAGGING = true;
    try { svg.setPointerCapture(evt.pointerId); } catch {}
    updateCurveFromPointer(evt);
  });
  svg.addEventListener("pointermove", evt => {
    if (!CURVE_DRAGGING) return;
    updateCurveFromPointer(evt);
  });
  const endDrag = () => { CURVE_DRAGGING = false; };
  svg.addEventListener("pointerup", endDrag);
  svg.addEventListener("pointercancel", endDrag);
}

function renderCurvePointsGrid() {
  const grid = document.getElementById("curvePtsGrid");
  if (!grid) return;
  const pts = getCurveActive(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR);
  grid.innerHTML = pts.map((v, i) => `
    <div class="curve-pt-cell">
      <label for="curvePt_${i}">${i + 1}</label>
      <input id="curvePt_${i}" type="number" min="0" max="1" step="0.02" value="${Number(v).toFixed(3)}" onchange="onCurvePointInput(${i}, this.value)">
    </div>`).join("");
}

function onCurvePointInput(idx, rawVal) {
  const num = Number(rawVal);
  if (!Number.isFinite(num)) return;
  const pts = getCurveActive(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR);
  pts[idx] = Math.max(0, Math.min(1, num));
  setDraftCurvePoints(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR, pts, { rebuildInputs: false });
}

function applyCurvePreset(kind) {
  if (kind === "default") {
    resetCurrentCurve();
    return;
  }
  const pts = [];
  for (let i = 0; i < 20; i++) {
    const t = i / 19;
    let y = t;
    if (kind === "linear") {
      y = t;
    } else if (kind === "floor") {
      y = Math.pow(t, 0.42);
    } else if (kind === "elite") {
      y = Math.pow(t, 2.2);
    } else if (kind === "scurve") {
      const s = x => 1 / (1 + Math.exp(-9 * (x - 0.5)));
      const s0 = s(0), s1 = s(1);
      y = (s(t) - s0) / (s1 - s0);
    } else if (kind === "cliff10") {
      y = i <= 9 ? (i / 9) * 0.85 : 0.85 + ((i - 9) / 10) * 0.15;
    }
    pts.push(Math.round(y * 10000) / 10000);
  }
  setDraftCurvePoints(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR, pts);
}

function applyCurvePower(rawExp) {
  const exp = Math.max(0.25, Math.min(3.5, Number(rawExp) || 1));
  const lbl = document.getElementById("curvePowerVal");
  if (lbl) lbl.textContent = exp.toFixed(2);
  const pts = Array.from({ length: 20 }, (_, i) => Math.round(Math.pow(i / 19, exp) * 10000) / 10000);
  setDraftCurvePoints(ACTIVE_CURVE_POOL, ACTIVE_CURVE_ATTR, pts);
}

function resetCurrentCurve() {
  if (DRAFT_CUSTOM_CURVES[ACTIVE_CURVE_POOL]) {
    delete DRAFT_CUSTOM_CURVES[ACTIVE_CURVE_POOL][ACTIVE_CURVE_ATTR];
  }
  updateCustomCurveBadge();
  renderCurvesEditor();
}

function resetAllCustomCurves() {
  DRAFT_CUSTOM_CURVES = { outfield: {}, gk: {} };
  updateCustomCurveBadge();
  renderCurvesEditor();
}

/* Dev Age Curve Editor + Live Outfield vs GK SVG Chart */
function syncDraftAgeCurveFromState() {
  const dev = STATE?.config?.development || {};
  const src = dev.age_factors && typeof dev.age_factors === "object" ? dev.age_factors : {};
  DRAFT_AGE_FACTORS = {};
  for (let age = 15; age <= 28; age++) {
    const k = String(age);
    const v = Number(src[k]);
    DRAFT_AGE_FACTORS[k] = Number.isFinite(v) ? v : DEFAULT_AGE_FACTORS[k];
  }
  const pp = Number(dev.post_peak_age_factor);
  DRAFT_POST_PEAK = Number.isFinite(pp) ? pp : 0.01;
  if (ACTIVE_SETTINGS_TAB === "devcurve") renderDevAgeCurveGrid();
}

function sampleDraftAgeFactor(effAge) {
  if (effAge <= 15) return Number(DRAFT_AGE_FACTORS["15"] ?? DEFAULT_AGE_FACTORS["15"]);
  if (effAge >= 29) return Number(DRAFT_POST_PEAK);
  const lo = Math.floor(effAge);
  const hi = Math.ceil(effAge);
  const vLo = lo >= 29 ? Number(DRAFT_POST_PEAK) : Number(DRAFT_AGE_FACTORS[String(lo)] ?? DEFAULT_AGE_FACTORS[String(lo)]);
  const vHi = hi >= 29 ? Number(DRAFT_POST_PEAK) : Number(DRAFT_AGE_FACTORS[String(hi)] ?? DEFAULT_AGE_FACTORS[String(hi)]);
  if (lo === hi) return vLo;
  const f = effAge - lo;
  return vLo * (1 - f) + vHi * f;
}

function renderDevAgeSvg() {
  const svg = document.getElementById("devAgeSvg");
  if (!svg) return;
  const ages = [];
  for (let a = 15; a <= 29; a++) ages.push(a);
  const gkShift = Number(document.getElementById("cfgGkShift")?.value ?? STATE?.config?.development?.gk_age_shift ?? 2.5) || 0;
  const outVals = ages.map(a => sampleDraftAgeFactor(a));
  const gkVals = ages.map(a => sampleDraftAgeFactor(a - gkShift));
  const maxY = Math.max(1.2, ...outVals, ...gkVals);
  const pad = { l: 42, r: 16, t: 16, b: 26, w: 640, h: 165 };
  const plotW = pad.w - pad.l - pad.r;
  const plotH = pad.h - pad.t - pad.b;
  const toX = i => pad.l + (i / (ages.length - 1)) * plotW;
  const toY = v => pad.t + (1 - Math.max(0, Math.min(maxY, v)) / maxY) * plotH;

  let gridHtml = "";
  const ticks = [0, 0.25, 0.5, 0.75, 1.0, maxY > 1.25 ? maxY : null].filter(x => x !== null);
  for (const tv of ticks) {
    const y = toY(tv).toFixed(1);
    gridHtml += `<line x1="${pad.l}" y1="${y}" x2="${pad.w - pad.r}" y2="${y}" stroke="rgba(148,163,184,.16)" stroke-width="1"/>`;
    gridHtml += `<text x="${pad.l - 7}" y="${Number(y) + 4}" text-anchor="end" fill="#8b949e" font-size="10">${tv.toFixed(2)}</text>`;
  }
  ages.forEach((a, i) => {
    const x = toX(i).toFixed(1);
    gridHtml += `<text x="${x}" y="${pad.h - 7}" text-anchor="middle" fill="#8b949e" font-size="10.5">${a === 29 ? "29+" : a}</text>`;
  });

  const outPoly = outVals.map((v, i) => `${toX(i).toFixed(1)},${toY(v).toFixed(1)}`).join(" ");
  const gkPoly = gkVals.map((v, i) => `${toX(i).toFixed(1)},${toY(v).toFixed(1)}`).join(" ");
  const outDots = outVals.map((v, i) => `<circle cx="${toX(i).toFixed(1)}" cy="${toY(v).toFixed(1)}" r="3.6" fill="var(--accent, #58a6ff)"><title>Outfield Age ${ages[i] === 29 ? "29+" : ages[i]}: ${v.toFixed(2)}</title></circle>`).join("");
  const gkDots = gkVals.map((v, i) => `<circle cx="${toX(i).toFixed(1)}" cy="${toY(v).toFixed(1)}" r="3" fill="var(--good, #3fb950)"><title>GK Age ${ages[i] === 29 ? "29+" : ages[i]}: ${v.toFixed(2)}</title></circle>`).join("");

  svg.innerHTML = `${gridHtml}
    <polyline points="${gkPoly}" fill="none" stroke="var(--good, #3fb950)" stroke-width="2" stroke-dasharray="5,3"/>
    <polyline points="${outPoly}" fill="none" stroke="var(--accent, #58a6ff)" stroke-width="2.4" stroke-linejoin="round"/>
    ${gkDots}${outDots}`;
}

function onDevAgeInputChange(key, rawVal) {
  const num = Math.max(0, Math.min(2, Number(rawVal) || 0));
  if (key === "post_peak") DRAFT_POST_PEAK = num;
  else DRAFT_AGE_FACTORS[key] = num;
  renderDevAgeSvg();
  updateFormulaStatusSummary();
}

function renderDevAgeCurveGrid() {
  const grid = document.getElementById("devAgeCurveGrid");
  if (!grid) return;
  const cells = [];
  for (let age = 15; age <= 28; age++) {
    const k = String(age);
    const val = DRAFT_AGE_FACTORS[k] ?? DEFAULT_AGE_FACTORS[k];
    cells.push(`<div class="age-cell"><label>Age ${age}</label><input type="number" step="0.05" min="0" max="2" value="${Number(val).toFixed(2)}" oninput="onDevAgeInputChange('${k}', this.value)"></div>`);
  }
  cells.push(`<div class="age-cell"><label>29+</label><input type="number" step="0.01" min="0" max="2" value="${Number(DRAFT_POST_PEAK).toFixed(2)}" oninput="onDevAgeInputChange('post_peak', this.value)"></div>`);
  grid.innerHTML = cells.join("");
  renderDevAgeSvg();
}

function resetDevAgeCurve() {
  DRAFT_AGE_FACTORS = { ...DEFAULT_AGE_FACTORS };
  DRAFT_POST_PEAK = 0.01;
  renderDevAgeCurveGrid();
  updateFormulaStatusSummary();
}

/* Export & Import Weighings Presets (FMPY27/exports/weighings/) */
function renderWeighingsDropdown(payload, selectedName = "") {
  const sel = document.getElementById("weighingPresetSelect");
  if (!sel) return;
  const prev = selectedName || sel.value || "";
  const presets = Array.isArray(payload?.presets) ? payload.presets : [];
  if (!presets.length) {
    sel.innerHTML = `<option value="">-- No saved weighings yet --</option>`;
    return;
  }
  sel.innerHTML = presets.map(p => {
    const tags = [];
    if (p.custom_weights_count) tags.push(`${p.custom_weights_count}W`);
    if (p.custom_role_mods_count) tags.push(`${p.custom_role_mods_count}R`);
    if (p.custom_curves_count) tags.push(`${p.custom_curves_count}C`);
    const suffix = tags.length ? ` (${tags.join(" · ")})` : "";
    return `<option value="${esc(p.name)}">${esc(p.name)}${suffix}</option>`;
  }).join("");
  if (prev && presets.some(p => p.name === prev)) sel.value = prev;
}

async function refreshWeighingsList(selectedName = "") {
  const res = await api("/api/weighings");
  if (STATE) STATE.weighings = res;
  renderWeighingsDropdown(res, selectedName);
  return res;
}

async function exportWeighingPresetAction() {
  const inp = document.getElementById("weighingExportName");
  const now = new Date();
  const pad2 = n => String(n).padStart(2, "0");
  const defaultName = `weighings_${now.getFullYear()}${pad2(now.getMonth() + 1)}${pad2(now.getDate())}_${pad2(now.getHours())}${pad2(now.getMinutes())}`;
  const rawName = (inp?.value || "").trim() || defaultName;
  try {
    const snap = formulaSettings();
    const res = await api("/api/weighings/export", {
      name: rawName,
      overwrite: true,
      dwrs: snap.dwrs,
      development: snap.development,
    });
    if (STATE) STATE.weighings = res.weighings;
    renderWeighingsDropdown(res.weighings, res.name);
    if (inp) inp.value = "";
    showFormulaSaveNotice(`✓ Exported ${res.name}.json`);
    showSaveToast(`✓ Exported to exports/weighings/${res.name}.json`);
  } catch (err) {
    showSettingsError(err);
  }
}

async function importSelectedWeighingAction() {
  const name = (document.getElementById("weighingPresetSelect")?.value || "").trim();
  if (!name) {
    showSettingsError(new Error("Select a saved weighing preset from exports/weighings/ first."));
    return;
  }
  const previous = STATE.config;
  try {
    const res = await api("/api/weighings/import", {
      name,
      persist: true,
      profile: LOADED_PROFILE,
    });
    populateState(res.state, true);
    if (res.weighings) renderWeighingsDropdown(res.weighings, name);
    showFormulaSaveNotice(`✓ Imported ${res.name}`);
    showSaveToast(`✓ Imported & applied ${res.name}`);
    refreshCalculatedView(previous);
  } catch (err) {
    showSettingsError(err);
  }
}

async function importWeighingFileAction(fileList) {
  const file = fileList && fileList[0];
  if (!file) return;
  const previous = STATE.config;
  try {
    const text = await file.text();
    const parsed = JSON.parse(text);
    if (!parsed || typeof parsed !== "object" || (!parsed.dwrs && !parsed.development)) {
      throw new Error("Invalid weighing JSON file (expected 'dwrs' or 'development' settings).");
    }
    const stem = String(file.name || "imported").replace(/\.json$/i, "").trim() || "imported";
    const res = await api("/api/weighings/import", {
      data: parsed,
      save_copy_as: stem,
      persist: true,
      profile: LOADED_PROFILE,
    });
    populateState(res.state, true);
    if (res.weighings) renderWeighingsDropdown(res.weighings, res.name);
    showFormulaSaveNotice(`✓ Imported ${res.name}`);
    showSaveToast(`✓ Imported ${file.name} & saved to exports/weighings/`);
    refreshCalculatedView(previous);
  } catch (err) {
    showSettingsError(err);
  }
}

async function deleteSelectedWeighingAction() {
  const name = (document.getElementById("weighingPresetSelect")?.value || "").trim();
  if (!name) {
    showSettingsError(new Error("No weighing preset selected to delete."));
    return;
  }
  try {
    const res = await api("/api/weighings/delete", { name });
    if (STATE) STATE.weighings = res.weighings;
    renderWeighingsDropdown(res.weighings);
    showFormulaSaveNotice(`✓ Deleted ${name}.json`);
  } catch (err) {
    showSettingsError(err);
  }
}

function currentUiAppearancePayload() {
  const theme = document.getElementById("uiThemeSelect")?.value || "oled";
  const density = document.getElementById("uiDensitySelect")?.value || "comfortable";
  const picked = (document.getElementById("uiAccentPicker")?.value || "").trim().toLowerCase();
  const defAcc = (THEME_DEFAULT_ACCENTS[theme] || "#60a5fa").toLowerCase();
  const accent = picked && picked !== defAcc ? picked : "";
  const high_contrast = Boolean(document.getElementById("uiHighContrast")?.checked);
  return { theme, density, accent, high_contrast };
}

function onUiAppearanceChange() {
  const uiCfg = currentUiAppearancePayload();
  applyUiTheme(uiCfg, true);
  if (STATE?.save && LAST_RESULT.rows.length) renderTable();
  clearTimeout(uiThemeSaveTimer);
  uiThemeSaveTimer = setTimeout(() => {
    api("/api/config", { ui: uiCfg, persist: true }).catch(() => {});
  }, 220);
}

function resetUiAccent() {
  const theme = document.getElementById("uiThemeSelect")?.value || "oled";
  const inp = document.getElementById("uiAccentPicker");
  if (inp) inp.value = THEME_DEFAULT_ACCENTS[theme] || "#60a5fa";
  onUiAppearanceChange();
}

function syncSettingsFacepackUI(rawDir) {
  const val = String(rawDir || "").trim();
  const inp = document.getElementById("settingsFacepackDir");
  const st = document.getElementById("settingsFacepackStatus");
  if (inp) inp.value = val;
  if (st) st.textContent = val ? `Active: ${val}` : "Disabled (Optional)";
}

async function saveSettingsFacepackText(rawDir) {
  const val = String(rawDir || "").trim();
  try {
    const saved = await api("/api/setup/save", { facepack_dir: val });
    if (STATE?.config) STATE.config.facepack_dir = val;
    if (saved.setup) renderSetupModal(saved.setup);
    syncSettingsFacepackUI(val);
    if (ACTIVE_DRAWER_PLAYER && document.getElementById("drawer")?.classList.contains("open")) {
      openPlayer(ACTIVE_DRAWER_PLAYER.uid, true);
    }
    showSaveToast(val ? "✓ Facepack folder updated" : "✓ Facepack disabled");
  } catch (err) {
    showSettingsError(err);
  }
}

async function browseSettingsFacepack() {
  const initial = document.getElementById("settingsFacepackDir")?.value?.trim() || "";
  try {
    const res = await api("/api/setup/browse_dir", { kind: "facepack_dir", initial_dir: initial });
    if (res.path) {
      await saveSettingsFacepackText(res.path);
    }
  } catch (err) {
    showSettingsError(err);
  }
}

async function clearSettingsFacepack() {
  await saveSettingsFacepackText("");
}

const FORMULA_CONTROLS = {
  dwrs: {rating_mode: "cfgRatingMode", include_hidden_hg: "cfgHidden", role_share: "cfgRoleShare", gk_role_share: "cfgGkRoleShare",
         key_factor: "cfgKey", preferable_factor: "cfgPref", min_position_rating: "cfgMinPos"},
  development: {dev_mode: "cfgDevMode", gap_aware: "cfgDevGap", prof_weight: "cfgProfW", amb_weight: "cfgAmbW", det_weight: "cfgDetW",
                work_rate_weight: "cfgWrW", natural_fitness_bonus: "cfgNf", injury_proneness_penalty: "cfgInj",
                gk_age_shift: "cfgGkShift", annual_ca_scale: "cfgCaScale"},
};

const RATING_MODEL_GUIDE = {
  strict: `<strong>FM27 Positional (10 Pure Position Groups)</strong>
    <ul>
      <li><strong>Best IP / OOP &amp; Pure IP / OOP:</strong> Pure FM27 match-engine weights across 10 positions (<code>GK, CB, FB/WB, DM, CM, WM, WM/W, CM/AM, AM/W, ST</code>) with zero arbitrary role tilts.</li>
      <li><strong>Target Role columns:</strong> Still score individual roles (e.g. <code>F9</code>, <code>IWB</code>, <code>SK</code>) using role tilts unless you tick <em>Use Positional (10 groups)</em> inside Target Roles.</li>
      <li><strong>Customizable in tabs:</strong> 10 Position Base Weights, 79 Role Tilts (for role columns), and 1–20 Attribute Curves.</li>
    </ul>`,
  empirical: `<strong>FM27 Role-Adjusted (All 79 Individual Roles)</strong>
    <ul>
      <li><strong>How it scores:</strong> Starts from the FM27 10-position weights &amp; 1–20 curves, then tilts every role using its per-role modifiers (<code>-2.0</code> to <code>+2.0</code>) everywhere — including Best/Pure IP &amp; OOP.</li>
      <li><strong>Role Tilt Share:</strong> Controls how strongly role identity tilts the base position weights (<code>0.00</code> = pure positional, <code>0.33</code> = default balanced role distinction).</li>
    </ul>`,
  legacy: `<strong>Classic (FM26 / ElectroHugin Formula)</strong>
    <ul>
      <li><strong>How it scores:</strong> Original 4-knot attribute curves weighted by each role's highlighted <strong>Key</strong> and <strong>Preferable</strong> attributes, plus role-share emphasis.</li>
      <li><strong>Active knobs:</strong> Outfield &amp; GK Role Tilt Share plus Key / Preferable Multipliers below.</li>
    </ul>`,
};

const DEV_MODEL_GUIDE = {
  empirical: `<strong>FM27 Growth Model:</strong> Models remaining CA capacity vs <code>(PA − CA)</code> with a Professionalism low-end floor, GK peak age shift, and zero Injury Proneness penalty.`,
  legacy: `<strong>Classic Linear:</strong> Original weighted sum of Professionalism, Ambition, Determination, and Work Rate with an Injury Proneness penalty.`,
};

const RATING_MODEL_NAMES = {
  strict: "FM27 Positional",
  empirical: "FM27 Role-Adjusted",
  legacy: "Classic (FM26 / ElectroHugin)",
};

function updateFormulaStatusSummary() {
  const pill = document.getElementById("formulaStatusPill");
  if (!pill) return;
  const numVal = (id, def) => {
    const el = document.getElementById(id);
    if (!el) return def;
    const n = Number(el.value);
    return Number.isFinite(n) ? n : def;
  };
  const parts = [];

  const rMode = document.getElementById("cfgRatingMode")?.value || "strict";
  const modelName = RATING_MODEL_NAMES[rMode] || "FM27 Positional";
  const incHid = document.getElementById("cfgHidden") ? Boolean(document.getElementById("cfgHidden").checked) : true;
  const minPos = numVal("cfgMinPos", 15);
  const rShare = numVal("cfgRoleShare", 0.33);
  const gkShare = numVal("cfgGkRoleShare", 0.20);
  const keyF = numVal("cfgKey", 1.5);
  const prefF = numVal("cfgPref", 1.2);
  const ratingEdits = [];
  if (!incHid) ratingEdits.push("No Hidden Stats");
  if (Math.abs(minPos - 15) > 1e-4) ratingEdits.push(`MinPos ${minPos}`);
  if (rMode !== "strict" && (Math.abs(rShare - 0.33) > 1e-4 || Math.abs(gkShare - 0.20) > 1e-4)) ratingEdits.push("Role Share");
  if (rMode === "legacy" && (Math.abs(keyF - 1.5) > 1e-4 || Math.abs(prefF - 1.2) > 1e-4)) ratingEdits.push("Key/Pref");
  if (ratingEdits.length) parts.push(`Formula (${ratingEdits.join(", ")})`);

  const posGroups = Object.keys(DRAFT_CUSTOM_WEIGHTS || {}).filter(k => Object.keys(DRAFT_CUSTOM_WEIGHTS[k] || {}).length > 0);
  if (posGroups.length) {
    const label = posGroups.length <= 3 ? posGroups.join(", ") : `${posGroups.length} positions`;
    parts.push(`Position Weights (${label})`);
  }

  const roleModIds = Object.keys(DRAFT_CUSTOM_ROLE_MODS || {}).filter(k => Object.keys(DRAFT_CUSTOM_ROLE_MODS[k] || {}).length > 0);
  if (roleModIds.length) {
    parts.push(`Role Tilts (${roleModIds.length} ${roleModIds.length === 1 ? "role" : "roles"})`);
  }

  const curveCnt = Object.keys(DRAFT_CUSTOM_CURVES?.outfield || {}).length + Object.keys(DRAFT_CUSTOM_CURVES?.gk || {}).length;
  if (curveCnt > 0) {
    parts.push(`Attribute Curves (${curveCnt})`);
  }

  const dMode = document.getElementById("cfgDevMode")?.value || "empirical";
  const dGap = Boolean(document.getElementById("cfgDevGap")?.checked);
  const devChanged =
    dMode !== "empirical" ||
    dGap !== false ||
    Math.abs(numVal("cfgProfW", 0.50) - 0.50) > 1e-4 ||
    Math.abs(numVal("cfgAmbW", 0.25) - 0.25) > 1e-4 ||
    Math.abs(numVal("cfgDetW", 0.25) - 0.25) > 1e-4 ||
    Math.abs(numVal("cfgNf", 0.06) - 0.06) > 1e-4 ||
    (dMode === "empirical" && (Math.abs(numVal("cfgGkShift", 2.5) - 2.5) > 1e-4 || Math.abs(numVal("cfgCaScale", 15.0) - 15.0) > 1e-4)) ||
    (dMode === "legacy" && (Math.abs(numVal("cfgWrW", 0.0) - 0.0) > 1e-4 || Math.abs(numVal("cfgInj", 0.0) - 0.0) > 1e-4));
  if (devChanged) parts.push(dMode !== "empirical" ? "Dev Formula (Classic Linear)" : "Dev Formula");

  let ageChanged = Math.abs(Number(DRAFT_POST_PEAK) - 0.01) > 1e-4;
  if (!ageChanged) {
    for (let age = 15; age <= 28; age++) {
      const k = String(age);
      if (Math.abs(Number(DRAFT_AGE_FACTORS[k] ?? DEFAULT_AGE_FACTORS[k]) - DEFAULT_AGE_FACTORS[k]) > 1e-4) {
        ageChanged = true;
        break;
      }
    }
  }
  if (ageChanged) parts.push("Dev Age Curve");

  if (!parts.length) {
    pill.className = "formula-status-pill is-default";
    pill.textContent = `Using default ${modelName} — no custom changes made`;
    pill.title = `All weights, role tilts, attribute curves, and development settings match ${modelName} defaults.`;
  } else {
    const summary = `${modelName} · Customized: ${parts.join(" · ")}`;
    pill.className = "formula-status-pill is-custom";
    pill.textContent = summary;
    pill.title = summary;
  }
}

document.getElementById("spaneFormulas")?.addEventListener("input", updateFormulaStatusSummary);
document.getElementById("spaneFormulas")?.addEventListener("change", updateFormulaStatusSummary);

function syncFormulaModeUI() {
  const roleMode = document.getElementById("cfgRatingMode")?.value || "strict";
  const usesRoleShare = roleMode === "empirical" || roleMode === "legacy";
  const isLegacyRole = roleMode === "legacy";
  const isLegacyDev = (document.getElementById("cfgDevMode")?.value || "empirical") === "legacy";

  const setHidden = (id, hidden) => { const el = document.getElementById(id); if (el) el.hidden = Boolean(hidden); };
  setHidden("rowRoleShare", !usesRoleShare);
  setHidden("rowGkRoleShare", !usesRoleShare);
  setHidden("rowKeyPref", !isLegacyRole);
  setHidden("rowGkShiftScale", isLegacyDev);
  setHidden("rowInjPenalty", !isLegacyDev);
  setHidden("rowWrW", !isLegacyDev);

  for (const [id, dis] of [
    ["cfgRoleShare", !usesRoleShare],
    ["cfgGkRoleShare", !usesRoleShare],
    ["cfgKey", !isLegacyRole],
    ["cfgPref", !isLegacyRole],
    ["cfgWrW", !isLegacyDev],
    ["cfgInj", !isLegacyDev],
    ["cfgGkShift", isLegacyDev],
    ["cfgCaScale", isLegacyDev],
  ]) {
    const el = document.getElementById(id);
    if (el) el.disabled = dis;
  }

  const rInfo = document.getElementById("ratingModelInfo");
  if (rInfo) rInfo.innerHTML = RATING_MODEL_GUIDE[roleMode] || RATING_MODEL_GUIDE.strict;
  const dInfo = document.getElementById("devModelInfo");
  if (dInfo) dInfo.innerHTML = DEV_MODEL_GUIDE[isLegacyDev ? "legacy" : "empirical"];
  updateFormulaStatusSummary();

  syncRoleSimplifyBar();
  if (pickerKind === "roles" && document.getElementById("selectionPop")?.style.display === "block") {
    renderSelectionList();
  }
  if (STATE) {
    updateRolePickerBtn();
    renderColModalBodyIfOpen();
    renderTable();
  }
}

function formulaSettings() {
  const settings = {};
  for (const [section, controls] of Object.entries(FORMULA_CONTROLS)) {
    settings[section] = {...STATE.config[section]};
    for (const [key, id] of Object.entries(controls)) {
      const el = document.getElementById(id);
      if (!el) continue;
      if (el.type === "checkbox") {
        settings[section][key] = el.checked;
      } else if (el.tagName === "SELECT") {
        settings[section][key] = el.value;
      } else {
        if (!Number.isFinite(el.valueAsNumber) || el.validity.rangeOverflow || el.validity.rangeUnderflow) {
          throw new Error("Enter a valid value for " + key.replaceAll("_", " "));
        }
        settings[section][key] = el.valueAsNumber;
      }
    }
  }
  settings.dwrs.custom_weights = JSON.parse(JSON.stringify(DRAFT_CUSTOM_WEIGHTS || {}));
  settings.dwrs.custom_curves = JSON.parse(JSON.stringify(DRAFT_CUSTOM_CURVES || { outfield: {}, gk: {} }));
  settings.dwrs.custom_role_mods = JSON.parse(JSON.stringify(DRAFT_CUSTOM_ROLE_MODS || {}));
  settings.development.age_factors = { ...DRAFT_AGE_FACTORS };
  settings.development.post_peak_age_factor = Number(DRAFT_POST_PEAK);
  settings.privacy = JSON.parse(JSON.stringify(DRAFT_PRIVACY || PRIVACY_DEFAULTS));
  if (settings.privacy.exclude_hidden_from_ratings) {
    settings.dwrs.include_hidden_hg = false;
  }
  return settings;
}

function refreshCalculatedView(previous) {
  const config = STATE.config;
  const dwrsChanged = JSON.stringify(previous.dwrs) !== JSON.stringify(config.dwrs);
  const privacyChanged = JSON.stringify(previous.privacy) !== JSON.stringify(config.privacy);
  if (privacyChanged) {
    normalizeVisibleSort();
    updatePrivacyBadge();
    renderColModalBodyIfOpen();
    renderTable();
    if (ACTIVE_DRAWER_PLAYER && document.getElementById("drawer").classList.contains("open")) {
      openPlayer(ACTIVE_DRAWER_PLAYER.uid, true);
    }
  } else {
    refreshDrawerSettings(JSON.stringify(previous.dwrs));
  }
  if (!STATE.save) return false;
  const q = currentQueryParams();
  const keys = [...q.columns, ...sortKeys, ...Object.keys(q.col_filters)];
  const devChanged = JSON.stringify(previous.development) !== JSON.stringify(config.development);
  const positionsChanged = previous.dwrs.min_position_rating !== config.dwrs.min_position_rating;
  if (privacyChanged ||
      (devChanged && keys.some(k => k === "dev_pct" || k === "ga_dev_pct" || k === "proj_ca")) ||
      (positionsChanged && (q.pos || keys.includes("positions"))) ||
      (dwrsChanged && keys.some(k => k.startsWith("role:") || /^(best|pure)_(ip|oop)_score$/.test(k)))) {
    runQuery();
    return true;
  }
  return false;
}

let formulaNoticeTimer = null;
function showFormulaSaveNotice(msg) {
  const el = document.getElementById("formulaSaveNotice");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(formulaNoticeTimer);
  formulaNoticeTimer = setTimeout(() => { el.classList.remove("show"); }, 550);
}

let saveToastTimer = null;
function showSaveToast(msg) {
  const el = document.getElementById("saveToast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(saveToastTimer);
  saveToastTimer = setTimeout(() => { el.classList.remove("show"); }, 550);
}

async function applyConfig({global = false, reset = false} = {}) {
  const previous = STATE.config;
  try {
    const payload = reset ? {reset: true} : formulaSettings();
    payload.persist = true;
    if (!global) payload.profile = LOADED_PROFILE;
    populateState(await api("/api/config", payload), true);
  } catch (err) {
    showSettingsError(err);
    return;
  }
  const target = (!global && LOADED_PROFILE) ? `${LOADED_PROFILE}.json` : "config.json";
  showFormulaSaveNotice(reset ? `✓ Reset (${target})` : `✓ Saved & Applied`);
  if (!refreshCalculatedView(previous)) {
    document.getElementById("statusLine").textContent = reset
      ? `Reset formula defaults in ${target}`
      : `Saved formula settings to ${target}`;
  }
}

/* Self-contained Profiles / Configs Manager (logic/profiles/*.json) */
let SELECTED_PROFILE = "";
let LOADED_PROFILE = "";
let PENDING_PROF_ACTION = null;

function gatherView() {
  return {
    visible: PREFS.visible.slice(),
    widths: { ...PREFS.widths },
    fitMode: PREFS.fitMode,
    freeze: PREFS.freeze,
    zoom: clampZoom(PREFS.zoom),
    sortKey,
    sortKeys: sortKeys.slice(),
    sortDir,
    sortDirs: {...sortDirs},
    col_filters: JSON.parse(JSON.stringify(COL_FILTERS)),
    adv_filters: JSON.parse(JSON.stringify(ADV_FILTERS)),
    simplify_roles: Boolean(PREFS.simplifyRoles),
    query: {
      scope: document.getElementById("fScope").value,
      club: document.getElementById("fClub").value,
      search: document.getElementById("fSearch").value,
      pos: document.getElementById("fPos").value,
      limit: document.getElementById("fLimit").value,
    },
  };
}

function gatherProfileSnapshot() {
  return {version: 2, ...gatherView(), currency: activeCurrency(), eur_per_gbp: STATE.config.eur_per_gbp,
          ...formulaSettings()};
}

function applyProfileData(name, data, triggerQuery = true) {
  if (!data || typeof data !== "object") return;
  if (Array.isArray(data.visible)) {
    const legacyRole = data.query?.role;
    const mapped = data.visible.map(k => (k === "target_score" && legacyRole) ? ("role:" + legacyRole) : k);
    const vis = mapped.filter(k => COL_MAP[k]);
    if (legacyRole && COL_MAP["role:" + legacyRole] && !vis.includes("role:" + legacyRole)) {
      vis.push("role:" + legacyRole);
    }
    PREFS.visible = vis.length ? vis : ["name"];
  }
  PREFS.widths = (data.widths && typeof data.widths === "object") ? { ...data.widths } : {};
  PREFS.fitMode = normalizeFitMode(data.fitMode);
  PREFS.freeze = data.freeze !== false;
  PREFS.simplifyRoles = typeof data.simplify_roles === "boolean" ? data.simplify_roles : false;
  syncRoleSimplifyBar();
  applyZoom(data.zoom ?? 100, { persist: false, syncNative: true });

  const legacyRoleSort = data.query?.role;
  const mapSortKey = k => (k === "target_score" && legacyRoleSort) ? ("role:" + legacyRoleSort) : k;
  const reqSortList = Array.isArray(data.sortKeys)
    ? data.sortKeys.map(mapSortKey).filter(k => k && COL_MAP[k])
    : [];
  const reqSort = mapSortKey(data.sortKey);
  const nextKeys = reqSortList.length ? reqSortList : [reqSort && COL_MAP[reqSort] ? reqSort : "ca"];
  setSortState(nextKeys, data.sortDir === "asc" ? "asc" : "desc", data.sortDirs || {});
  closeSelectionPop();
  positionAnchorId = null;
  skillAnchorId = null;
  COL_FILTERS = (data.col_filters && typeof data.col_filters === "object")
    ? JSON.parse(JSON.stringify(data.col_filters))
    : {};
  ADV_FILTERS = (data.adv_filters && typeof data.adv_filters === "object")
    ? JSON.parse(JSON.stringify(data.adv_filters))
    : {};

  normalizeVisibleSort();
  const q = data.query || {};
  const scope = document.getElementById("fScope");
  scope.value = q.scope || scope.options[0].value;
  document.getElementById("fClub").value = q.club || "";
  document.getElementById("fClub").style.display = scope.value === "club" ? "" : "none";
  document.getElementById("fSearch").value = q.search || "";
  document.getElementById("fPos").value = q.pos || "";
  const limit = document.getElementById("fLimit");
  limit.value = String(q.limit || Array.from(limit.options).find(opt => opt.defaultSelected).value);

  LOADED_PROFILE = name || "";
  SELECTED_PROFILE = name || SELECTED_PROFILE;

  const fRow = document.getElementById("theadFilters");
  if (fRow) fRow.dataset.sig = "";
  updateRolePickerBtn();
  renderExportOptions();
  renderTable();
  reRenderDrawer();
  renderColModalBodyIfOpen();
  renderProfileStatusUI();
  savePrefs();
  if (triggerQuery && STATE?.save) runQuery();
}

function renderProfileStatusUI() {
  const save = document.getElementById("btnSaveFormulas");
  save.textContent = LOADED_PROFILE ? `Save & Apply to ${LOADED_PROFILE}` : "Save & Apply";
  document.getElementById("btnSaveGlobalFormulas").hidden = !LOADED_PROFILE;
  const list = STATE?.profiles || [];
  const autoName = STATE?.default_profile || "";
  const countEl = document.getElementById("profileCount");
  if (countEl) countEl.textContent = String(list.length);

  const pill = document.getElementById("autoLoadPill");
  if (pill) {
    const parts = [];
    if (LOADED_PROFILE) parts.push(`Active: ${LOADED_PROFILE}`);
    parts.push(autoName ? `★ Auto: ${autoName}` : "Auto-Load: None");
    pill.textContent = parts.join(" · ");
    pill.className = "pill" + (autoName || LOADED_PROFILE ? " ok" : "");
  }

  const autoInfo = document.getElementById("profAutoInfo");
  const activeInfo = document.getElementById("profActiveInfo");
  const selInfo = document.getElementById("profSelInfo");
  if (autoInfo) autoInfo.textContent = autoName || "None";
  if (activeInfo) activeInfo.textContent = LOADED_PROFILE || "Custom / Unsaved";
  if (selInfo) selInfo.textContent = SELECTED_PROFILE || "None";

  if (SELECTED_PROFILE && !list.some(p => p.name === SELECTED_PROFILE)) SELECTED_PROFILE = "";
  const hasSel = Boolean(SELECTED_PROFILE);
  const selEntry = list.find(p => p.name === SELECTED_PROFILE);
  const bLoad = document.getElementById("btnProfLoad");
  const bOver = document.getElementById("btnProfOverwrite");
  const bRen = document.getElementById("btnProfRename");
  const bAuto = document.getElementById("btnProfAuto");
  const bDel = document.getElementById("btnProfDelete");
  if (bLoad) bLoad.disabled = !hasSel;
  if (bOver) bOver.disabled = !hasSel;
  if (bRen) bRen.disabled = !hasSel;
  if (bDel) bDel.disabled = !hasSel;
  if (bAuto) {
    bAuto.disabled = !hasSel;
    bAuto.textContent = selEntry?.auto_load ? "Unset Auto-Load" : "Set Auto-Load";
    bAuto.className = selEntry?.auto_load ? "active" : "";
  }
}

function showProfMsg(htmlStr, isOk = false) {
  const el = document.getElementById("profMsg");
  if (!el) return;
  if (!htmlStr) {
    el.classList.remove("open", "ok");
    el.innerHTML = "";
    return;
  }
  el.innerHTML = htmlStr;
  el.classList.toggle("ok", Boolean(isOk));
  el.classList.add("open");
}

function toggleProfileModal() {
  const bd = document.getElementById("profileModalBackdrop");
  if (!bd) return;
  if (bd.classList.contains("open")) { closeProfileModal(); return; }
  PENDING_PROF_ACTION = null;
  showProfMsg("");
  if (!SELECTED_PROFILE && LOADED_PROFILE) SELECTED_PROFILE = LOADED_PROFILE;
  bd.classList.add("open");
  renderProfileModalList();
}

function closeProfileModal() {
  PENDING_PROF_ACTION = null;
  showProfMsg("");
  document.getElementById("profileModalBackdrop")?.classList.remove("open");
}

function selectProfile(name) {
  SELECTED_PROFILE = name;
  if (PENDING_PROF_ACTION && PENDING_PROF_ACTION.name !== name) PENDING_PROF_ACTION = null;
  renderProfileStatusUI();
  renderProfileModalList();
}

function renderProfileModalList() {
  renderProfileStatusUI();
  const listEl = document.getElementById("profileList");
  if (!listEl) return;
  const list = STATE?.profiles || [];
  if (!list.length) {
    listEl.innerHTML = `<div class="muted" style="padding:20px;text-align:center">No saved configs in <code>logic\\profiles</code> yet — enter a name above and click <strong>Save New</strong>.</div>`;
    return;
  }
  listEl.innerHTML = list.map(p => {
    const isSel = SELECTED_PROFILE === p.name;
    const isLoaded = LOADED_PROFILE === p.name;
    const badges = [
      p.auto_load ? `<span class="pill ok">★ Auto-Load</span>` : "",
      isLoaded ? `<span class="pill" style="border-color:var(--accent);color:var(--accent)">Active</span>` : "",
    ].filter(Boolean).join("");
    const mdate = p.mtime ? new Date(p.mtime * 1000).toLocaleString() : "";

    let inlineHtml = "";
    if (PENDING_PROF_ACTION && PENDING_PROF_ACTION.name === p.name) {
      if (PENDING_PROF_ACTION.mode === "rename") {
        inlineHtml = `<div class="prof-inline-confirm" onclick="event.stopPropagation()">
          <input id="profRenameInput" type="text" value="${esc(p.name)}" onkeydown="if (event.key==='Enter') confirmRenameProfile(); if (event.key==='Escape') cancelProfileAction();">
          <button class="primary" onclick="confirmRenameProfile()">Save Name</button>
          <button onclick="cancelProfileAction()">Cancel</button>
        </div>`;
      } else if (PENDING_PROF_ACTION.mode === "overwrite") {
        inlineHtml = `<div class="prof-inline-confirm" onclick="event.stopPropagation()">
          <span>Overwrite <strong>${esc(p.name)}</strong> with current layout &amp; all settings?</span>
          <button class="primary" onclick="confirmOverwriteProfile()">Yes, Overwrite</button>
          <button onclick="cancelProfileAction()">Cancel</button>
        </div>`;
      } else if (PENDING_PROF_ACTION.mode === "delete") {
        inlineHtml = `<div class="prof-inline-confirm" onclick="event.stopPropagation()">
          <span style="color:#ff938e">Delete <strong>${esc(p.name)}.json</strong>?</span>
          <button class="danger" onclick="confirmDeleteProfile()">Yes, Delete</button>
          <button onclick="cancelProfileAction()">Cancel</button>
        </div>`;
      }
    }

    return `<div class="prof-row ${isSel ? "selected" : ""}" onclick="selectProfile('${esc(p.name)}')" ondblclick="loadProfileByName('${esc(p.name)}')">
      <div class="prof-row-top">
        <div class="prof-title"><span>${esc(p.name)}</span>${badges}</div>
        <span class="muted">${p.cols} cols · ${esc(p.currency || "EUR")}</span>
      </div>
      <div class="prof-meta">${p.role_share !== "" ? "Role Share " + esc(p.role_share) + " · " : ""}${esc(mdate)}</div>
      ${inlineHtml}
    </div>`;
  }).join("");

  if (PENDING_PROF_ACTION?.mode === "rename") {
    const inp = document.getElementById("profRenameInput");
    if (inp) { inp.focus(); inp.select(); }
  }
}

async function saveProfileAction(overwrite, forcedName = null) {
  const inp = document.getElementById("profNewName");
  const name = (forcedName !== null ? forcedName : (inp?.value || "")).trim();
  if (!name) {
    showProfMsg(`<span>Enter a config name first.</span><button class="mini-btn" onclick="showProfMsg('')">OK</button>`);
    inp?.focus();
    return;
  }
  let snap;
  try { snap = gatherProfileSnapshot(); }
  catch (err) { showSettingsError(err); return; }
  await flushView();
  const previous = STATE.config;
  const res = await fetch("/api/profiles/save", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ name, overwrite, data: snap }),
  });
  const body = await res.json();
  if (res.status === 409 && body.exists) {
    showProfMsg(`<span>Config <strong>${esc(body.name)}</strong> already exists.</span>
      <div class="group"><button class="primary mini-btn" onclick="saveProfileAction(true, '${esc(body.name)}')">Overwrite Existing</button><button class="mini-btn" onclick="showProfMsg('')">Cancel</button></div>`);
    return;
  }
  if (!res.ok) {
    showProfMsg(`<span style="color:var(--bad)">${esc(body.error || "Save failed")}</span><button class="mini-btn" onclick="showProfMsg('')">Close</button>`);
    return;
  }
  LOADED_PROFILE = body.name;
  SELECTED_PROFILE = body.name;
  populateState(body.state, true);
  refreshCalculatedView(previous);
  if (inp) inp.value = "";
  showProfMsg(`<span>Saved <strong>${esc(body.name)}</strong> inside <code>logic\\profiles</code>.</span><button class="mini-btn" onclick="showProfMsg('')">OK</button>`, true);
  showSaveToast(`✓ Saved ${body.name}`);
  renderProfileModalList();
}

async function loadProfileByName(name) {
  if (!name) return;
  const previousDwrs = JSON.stringify(STATE?.config?.dwrs);
  await flushView();
  const res = await api("/api/profiles/load", {name});
  populateState(res.state, true);
  applyProfileData(res.name, res.profile, true);
  refreshDrawerSettings(previousDwrs);
  showProfMsg(`<span>Loaded <strong>${esc(res.name)}</strong>.</span><button class="mini-btn" onclick="showProfMsg('')">OK</button>`, true);
  renderProfileModalList();
}

function loadSelectedProfile() {
  if (SELECTED_PROFILE) loadProfileByName(SELECTED_PROFILE);
}

function startProfileAction(mode) {
  if (!SELECTED_PROFILE) return;
  showProfMsg("");
  PENDING_PROF_ACTION = { mode, name: SELECTED_PROFILE };
  renderProfileModalList();
}

function cancelProfileAction() {
  PENDING_PROF_ACTION = null;
  renderProfileModalList();
}

async function confirmOverwriteProfile() {
  const name = PENDING_PROF_ACTION?.name;
  if (!name) return;
  PENDING_PROF_ACTION = null;
  await saveProfileAction(true, name);
}

async function confirmRenameProfile() {
  const oldName = PENDING_PROF_ACTION?.name;
  const newName = (document.getElementById("profRenameInput")?.value || "").trim();
  if (!oldName || !newName) return;
  const res = await fetch("/api/profiles/rename", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ old_name: oldName, new_name: newName, overwrite: false }),
  });
  const body = await res.json();
  if (!res.ok) {
    showProfMsg(`<span style="color:var(--bad)">${esc(body.error || "Rename failed")}</span><button class="mini-btn" onclick="showProfMsg('')">OK</button>`);
    return;
  }
  PENDING_PROF_ACTION = null;
  STATE.profiles = body.profiles || [];
  STATE.default_profile = body.default_profile || "";
  if (LOADED_PROFILE === oldName) LOADED_PROFILE = body.name;
  SELECTED_PROFILE = body.name;
  showProfMsg(`<span>Renamed to <strong>${esc(body.name)}</strong>.</span><button class="mini-btn" onclick="showProfMsg('')">OK</button>`);
  renderProfileModalList();
}

async function confirmDeleteProfile() {
  const name = PENDING_PROF_ACTION?.name;
  if (!name) return;
  const body = await api("/api/profiles/delete", { name });
  PENDING_PROF_ACTION = null;
  STATE.profiles = body.profiles || [];
  STATE.default_profile = body.default_profile || "";
  if (LOADED_PROFILE === name) LOADED_PROFILE = "";
  if (SELECTED_PROFILE === name) SELECTED_PROFILE = "";
  showProfMsg(`<span>Deleted <strong>${esc(name)}.json</strong>.</span><button class="mini-btn" onclick="showProfMsg('')">OK</button>`);
  renderProfileModalList();
}

async function toggleAutoLoadSelected() {
  if (!SELECTED_PROFILE) return;
  const selEntry = (STATE?.profiles || []).find(p => p.name === SELECTED_PROFILE);
  const nextDefault = selEntry?.auto_load ? "" : SELECTED_PROFILE;
  const body = await api("/api/profiles/set_default", { name: nextDefault });
  STATE.profiles = body.profiles || [];
  STATE.default_profile = body.default_profile || "";
  showProfMsg(nextDefault
    ? `<span><strong>${esc(nextDefault)}</strong> set as Auto-Load on startup.</span><button class="mini-btn" onclick="showProfMsg('')">OK</button>`
    : `<span>Auto-Load cleared.</span><button class="mini-btn" onclick="showProfMsg('')">OK</button>`);
  renderProfileModalList();
}

function viewNeedsSeasonStats() {
  normalizeVisibleSort();
  const filters = buildServerColFilters();
  return ["caps", "apps", "goals", "assists", "avg_rating"].some(
    key => PREFS.visible.includes(key) || sortKeys.includes(key) || key in filters
  );
}

let SAVE_SCAN_SEQ = 0;

function closeSavePop() {
  const pop = document.getElementById("savePop");
  if (pop) pop.style.display = "none";
}

function fmtSaveMtime(sec) {
  if (!sec) return "";
  const d = new Date(sec * 1000);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + " " + d.toTimeString().slice(0, 5);
}

function renderSavePopList(saves, activeSave, loading = false) {
  const listEl = document.getElementById("savePopList");
  const foot = document.getElementById("savePopFoot");
  const badge = document.getElementById("savePopBadge");
  if (foot) foot.hidden = !activeSave?.path;
  if (badge) badge.textContent = loading ? "scanning..." : `${(saves || []).length} live`;
  if (!listEl) return;
  const items = Array.isArray(saves) ? saves : [];
  if (!items.length) {
    listEl.innerHTML = `<div style="padding:10px;font-size:12px;color:var(--muted)">${loading ? "Scanning FM27 saves folder..." : "No .fm saves found in your configured games folder. Check Setup → Folders & Paths."}</div>`;
    return;
  }
  const activePath = activeSave?.path || "";
  listEl.innerHTML = items.map(s => {
    const isCur = Boolean(activePath && s.path === activePath);
    const meta = [s.size ? fmtExportSize(s.size) : "", fmtSaveMtime(s.mtime)].filter(Boolean).join(" · ");
    return `<div class="ep-item ${isCur ? "selected" : ""}" onclick="selectSavePath('${esc(s.path.replace(/\\/g, "\\\\").replace(/'/g, "\\'"))}')">
      <span class="ep-name" title="${esc(s.name)}">${esc(s.name)}</span>
      <span class="ep-meta">${esc(meta)}</span>
    </div>`;
  }).join("");
}

function toggleSavePop(ev) {
  ev.stopPropagation();
  hideTip();
  closeColCtxMenu();
  const pop = document.getElementById("savePop");
  const btn = document.getElementById("saveDropBtn");
  if (!pop || !btn || btn.disabled) return;
  if (pop.style.display === "block") {
    closeSavePop();
    return;
  }
  closeNationPop();
  closeSelectionPop();
  closeExportPop();

  // Open immediately with current list and concurrently scan disk for latest .fm saves.
  renderSavePopList(STATE?.files?.saves || [], STATE?.save || null, true);
  pop.style.display = "block";
  const br = btn.getBoundingClientRect();
  const pr = pop.getBoundingClientRect();
  pop.style.left = Math.max(8, Math.min(window.innerWidth - pr.width - 8, br.left)) + "px";
  pop.style.top = (br.bottom + pr.height + 8 <= window.innerHeight ? br.bottom + 4 : Math.max(8, br.top - pr.height - 4)) + "px";

  const seq = ++SAVE_SCAN_SEQ;
  api("/api/saves").then(res => {
    const saves = res.saves || [];
    if (STATE?.files) STATE.files.saves = saves;
    if (seq === SAVE_SCAN_SEQ && pop.style.display === "block") {
      renderSavePopList(saves, STATE?.save || null, false);
    }
  }).catch(err => {
    if (seq === SAVE_SCAN_SEQ && pop.style.display === "block") {
      const badge = document.getElementById("savePopBadge");
      if (badge) badge.textContent = "error";
    }
    document.getElementById("statusLine").textContent = "Save list error: " + err.message;
  });
}

function selectSavePath(path) {
  closeSavePop();
  return requestSave("/api/load_save", {path}, path ? "Loading save..." : "Unloading save...");
}

function showSaveLoadingOverlay(title, sub) {
  const ov = document.getElementById("saveLoadingOverlay");
  const t = document.getElementById("loadOverlayTitle");
  const s = document.getElementById("loadOverlaySub");
  if (t && title) t.textContent = title;
  if (s && sub !== undefined) s.textContent = sub;
  if (ov) ov.classList.add("open");
}

function hideSaveLoadingOverlay() {
  const ov = document.getElementById("saveLoadingOverlay");
  if (ov) ov.classList.remove("open");
}

async function requestSave(url, payload, message) {
  const saveBtn = document.getElementById("saveDropBtn");
  const reload = document.getElementById("btnReloadSave");
  const status = document.getElementById("statusLine");
  const prevSavePath = STATE?.save?.path || "";
  const rawPath = String(payload?.path || "");
  const fileName = rawPath ? rawPath.split(/[\\/]/).pop() : "";
  if (saveBtn) saveBtn.disabled = true;
  if (reload) reload.disabled = true;
  cancelFilterQuery();
  if (activeQueryCtrl) {
    try { activeQueryCtrl.abort(); } catch (_) {}
    activeQueryCtrl = null;
  }
  ++queryVersion;
  status.textContent = message;
  showSaveLoadingOverlay(
    message,
    fileName ? `Reading ${fileName}...` : "Unloading save..."
  );
  try {
    const st = await api(url, {...payload, include_stats: viewNeedsSeasonStats()});
    const nextSavePath = st.save?.path || "";
    if (nextSavePath !== prevSavePath) {
      LAST_RESULT = { total_matched: 0, returned: 0, elapsed_ms: 0, rows: [] };
      closeDrawer();
      ACTIVE_DRAWER_PLAYER = null;
    }
    populateState(st);
    if (nextSavePath !== prevSavePath) renderTable();
    if (reload) reload.disabled = true;
    if (st.save) {
      showSaveLoadingOverlay(
        `Preparing ${st.save.name}...`,
        `${Number(st.save.player_count || 0).toLocaleString()} players indexed — loading table...`
      );
      await runQuery();
    } else {
      LAST_RESULT = { total_matched: 0, returned: 0, elapsed_ms: 0, rows: [] };
      renderTable();
    }
  } catch (err) {
    status.textContent = "Save error: " + err.message;
  } finally {
    hideSaveLoadingOverlay();
    if (saveBtn) saveBtn.disabled = false;
    if (reload) reload.disabled = !STATE?.save;
  }
}

function reloadCurrentSave() {
  if (STATE?.save?.path) return requestSave("/api/load_save", {path: STATE.save.path}, "Reloading save...");
}

let EXPORT_POP_SEL = new Set();
let EXPORT_ANCHOR_PATH = "";
let LAST_EXP_VER = 0;
let EXPORT_WATCH_CTRL = null;

function fmtExportSize(bytes) {
  const b = Number(bytes || 0);
  if (b >= 1024 * 1024) return (b / (1024 * 1024)).toFixed(1) + " MB";
  return Math.max(1, Math.round(b / 1024)) + " KB";
}

function fmtExportTime(sec) {
  if (!sec) return "";
  const d = new Date(sec * 1000);
  return d.toTimeString().slice(0, 8);
}

function renderExportOptions() {
  if (!STATE) return;
  if (typeof STATE.exp_ver === "number") LAST_EXP_VER = STATE.exp_ver;
  const btn = document.getElementById("exportDropBtn");
  const lbl = document.getElementById("exportBtnLabel");
  if (!btn || !lbl) return;
  const active = STATE.active_export;
  if (!active) {
    lbl.textContent = "None (Full Save)";
    btn.classList.remove("active-e");
  } else if (isExportBypassedForScope()) {
    lbl.textContent = `Paused: ${active.name} (${active.uids.toLocaleString()})`;
    btn.classList.remove("active-e");
  } else {
    lbl.textContent = `${active.name} (${active.uids.toLocaleString()})`;
    btn.classList.add("active-e");
  }
}

function updateExportListing(data) {
  if (!STATE?.files || data.exp_ver < LAST_EXP_VER) return;
  STATE.exp_ver = data.exp_ver;
  STATE.files.exports = data.exports;
  STATE.active_export = data.active_export;
  renderExportOptions();
  if (document.getElementById("exportPop")?.style.display === "block") renderExportPopList();
}

async function refreshExports(quiet = false) {
  try {
    const res = await api("/api/exports");
    updateExportListing(res);
    if (!quiet) {
      document.getElementById("statusLine").textContent = `Exports refreshed (${(res.exports || []).length} file(s))`;
    }
  } catch (err) {
    if (!quiet) document.getElementById("statusLine").textContent = "Error: " + err.message;
  }
}

function stopExportWatch() {
  if (EXPORT_WATCH_CTRL) {
    try { EXPORT_WATCH_CTRL.abort(); } catch (_) {}
    EXPORT_WATCH_CTRL = null;
  }
}

async function startExportWatch() {
  stopExportWatch();
  const pop = document.getElementById("exportPop");
  if (!pop || pop.style.display !== "block") return;
  const ctrl = new AbortController();
  EXPORT_WATCH_CTRL = ctrl;
  try {
    while (pop.style.display === "block" && EXPORT_WATCH_CTRL === ctrl) {
      const res = await fetch(`/api/exports/watch?since=${LAST_EXP_VER}`, { signal: ctrl.signal });
      if (!res.ok) break;
      const data = await res.json();
      if (data.changed && EXPORT_WATCH_CTRL === ctrl) updateExportListing(data);
    }
  } catch (_) {
    // Aborted on close or transient timeout
  } finally {
    if (EXPORT_WATCH_CTRL === ctrl) EXPORT_WATCH_CTRL = null;
  }
}

function closeExportPop() {
  stopExportWatch();
  const pop = document.getElementById("exportPop");
  if (pop) pop.style.display = "none";
}

function updateExportApplyBtn() {
  const b = document.getElementById("btnApplyExports");
  if (!b) return;
  const n = EXPORT_POP_SEL.size;
  b.textContent = n > 1 ? `Merge Selected (${n})` : (n === 1 ? "Apply Selected (1)" : "Apply Selected");
}

function renderExportPopList() {
  const list = document.getElementById("exportPopList");
  const exportsList = STATE?.files?.exports || [];
  updateExportApplyBtn();
  if (!list) return;
  if (!exportsList.length) {
    list.innerHTML = `<div style="padding:10px;font-size:12px;color:var(--muted)">No exports found yet. Press F8 in FM27 — new CSVs appear here automatically.</div>`;
    return;
  }
  list.innerHTML = exportsList.map((e, idx) => {
    const checked = EXPORT_POP_SEL.has(e.path);
    const meta = [fmtExportSize(e.size), fmtExportTime(e.mtime)].filter(Boolean).join(" · ");
    return `<div class="ep-item ${checked ? "selected" : ""}" onclick="onExportRowClick(event, ${idx})">
      <input type="checkbox" ${checked ? "checked" : ""} onclick="event.stopPropagation()" onchange="onExportChkChange(this.checked, ${idx})">
      <span class="ep-name" title="${esc(e.name)}">${esc(e.name)}</span>
      <span class="ep-meta">${esc(meta)}</span>
      ${/\.csv$/i.test(e.name) ? `<button type="button" class="danger ep-delete" data-path="${esc(e.path)}" aria-label="Delete ${esc(e.name)}" onclick="event.stopPropagation(); deleteExportCsv(this)">Delete</button>` : ""}
    </div>`;
  }).join("");
}

async function deleteExportCsv(button) {
  const path = button.dataset.path;
  if (!window.confirm(`Permanently delete this CSV file?\n\n${path}`)) return;
  button.disabled = true;
  try {
    const result = await api("/api/delete_export_csv", {path});
    EXPORT_POP_SEL.delete(path);
    if (EXPORT_ANCHOR_PATH === path) EXPORT_ANCHOR_PATH = "";
    updateExportListing(result);
    if (result.active_changed && STATE?.save) await runQuery();
  } catch (err) {
    document.getElementById("statusLine").textContent = "Error: " + err.message;
    await refreshExports(true);
  } finally {
    button.disabled = false;
  }
}

function onExportChkChange(checked, idx) {
  const exportsList = STATE?.files?.exports || [];
  const item = exportsList[idx];
  if (!item) return;
  if (checked) EXPORT_POP_SEL.add(item.path);
  else EXPORT_POP_SEL.delete(item.path);
  EXPORT_ANCHOR_PATH = item.path;
  renderExportPopList();
}

async function onExportRowClick(e, idx) {
  const exportsList = STATE?.files?.exports || [];
  const item = exportsList[idx];
  if (!item) return;
  if (e.shiftKey) {
    let aIdx = EXPORT_ANCHOR_PATH ? exportsList.findIndex(x => x.path === EXPORT_ANCHOR_PATH) : -1;
    if (aIdx < 0) aIdx = idx;
    const lo = Math.min(aIdx, idx);
    const hi = Math.max(aIdx, idx);
    const rangePaths = exportsList.slice(lo, hi + 1).map(x => x.path);
    EXPORT_POP_SEL = (e.ctrlKey || e.metaKey)
      ? new Set([...EXPORT_POP_SEL, ...rangePaths])
      : new Set(rangePaths);
    renderExportPopList();
    return;
  }
  if (e.ctrlKey || e.metaKey) {
    if (EXPORT_POP_SEL.has(item.path)) EXPORT_POP_SEL.delete(item.path);
    else EXPORT_POP_SEL.add(item.path);
    EXPORT_ANCHOR_PATH = item.path;
    renderExportPopList();
    return;
  }
  EXPORT_POP_SEL = new Set([item.path]);
  EXPORT_ANCHOR_PATH = item.path;
  await applyMergedExports();
}

function toggleExportPop(ev) {
  ev.stopPropagation();
  hideTip();
  closeColCtxMenu();
  const pop = document.getElementById("exportPop");
  const btn = document.getElementById("exportDropBtn");
  if (!pop || !btn) return;
  if (pop.style.display === "block") {
    closeExportPop();
    return;
  }
  closeNationPop();
  closeSelectionPop();
  closeSavePop();

  // Open immediately and concurrently refresh live folder contents + live directory watcher.
  EXPORT_POP_SEL = new Set(STATE?.active_export?.paths || []);
  EXPORT_ANCHOR_PATH = STATE?.active_export?.paths?.[0] || "";
  renderExportPopList();
  pop.style.display = "block";
  const br = btn.getBoundingClientRect();
  const pr = pop.getBoundingClientRect();
  pop.style.left = Math.max(8, Math.min(window.innerWidth - pr.width - 8, br.left)) + "px";
  pop.style.top = (br.bottom + pr.height + 8 <= window.innerHeight ? br.bottom + 4 : Math.max(8, br.top - pr.height - 4)) + "px";

  refreshExports(true).then(() => {
    if (pop.style.display === "block") startExportWatch();
  });
}

async function applyMergedExports() {
  const paths = [...EXPORT_POP_SEL];
  closeExportPop();
  populateState(await api("/api/set_export", {paths}));
  if (paths.length) document.getElementById("fScope").value = "all";
  onScopeChange();
}

async function clearMergedExports() {
  EXPORT_POP_SEL.clear();
  EXPORT_ANCHOR_PATH = "";
  closeExportPop();
  populateState(await api("/api/set_export", {paths: []}));
  onScopeChange();
}

async function handleExportFiles(fileList) {
  const files = [...(fileList || [])].filter(Boolean);
  if (!files.length) return;
  const loaded = await Promise.all(files.map(async f => ({filename: f.name, text: await f.text()})));
  const payload = loaded.length === 1 ? loaded[0] : {files: loaded};
  populateState(await api("/api/upload_export", payload));
  document.getElementById("fScope").value = "all";
  onScopeChange();
}

async function runVerify() {
  const badge = document.getElementById("parityBadge");
  if (badge) {
    badge.style.display = "";
    badge.textContent = "Testing...";
    badge.className = "pill";
  }
  const res = await api("/api/verify", {});
  if (badge) {
    badge.textContent = res.ok ? `Tests ${res.run}/${res.run} OK` : `Tests FAILED (${res.failures + res.errors})`;
    badge.className = "pill " + (res.ok ? "ok" : "err");
  }
}

async function downloadCsv(allRoles) {
  const params = currentQueryParams();
  params.offset = 0;
  params.all_roles = allRoles;
  params.currency = activeCurrency();
  const res = await fetch("/api/export_csv", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(params)
  });
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = allRoles ? "fm27_players_79_roles.csv" : "fm27_players.csv";
  a.click();
  // Delay revocation so WebView2's Save As dialog finishes reading the blob URL.
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

async function shutdownApp() {
  try { await flushView(); }
  catch (err) { showSettingsError(err); return; }
  await fetch("/api/shutdown", {method: "POST"});
  document.body.innerHTML = "<div style='padding:40px;font-family:sans-serif'>Analyzer stopped. You can close this tab.</div>";
}

/* Hover tooltip overlay near mouse (instant on role rating headers) */
const tipEl = document.getElementById("hoverTip");
const ttTitle = document.getElementById("ttTitle");
const ttBody = document.getElementById("ttBody");
let tipTimer = null;
let tipTarget = null;
let lastMouseX = 0, lastMouseY = 0;

function hideTip() {
  clearTimeout(tipTimer);
  tipTimer = null;
  tipTarget = null;
  tipEl.style.display = "none";
}

function positionTip(x, y) {
  tipEl.style.display = "block";
  const r = tipEl.getBoundingClientRect();
  const pad = 12;
  let left = x + 16;
  let top = y + 18;
  if (left + r.width + pad > window.innerWidth) left = Math.max(pad, x - r.width - 14);
  if (top + r.height + pad > window.innerHeight) top = Math.max(pad, y - r.height - 14);
  tipEl.style.left = left + "px";
  tipEl.style.top = top + "px";
}

function showTipFor(target) {
  if (!target) return;
  if (target.dataset.tipTitle) {
    ttTitle.textContent = target.dataset.tipTitle;
    ttBody.textContent = target.dataset.tipBody || "";
    positionTip(lastMouseX, lastMouseY);
  } else if (target.dataset.cellTip && target.scrollWidth > target.clientWidth + 1) {
    ttTitle.textContent = "Full Cell Value";
    ttBody.textContent = target.textContent.trim();
    positionTip(lastMouseX, lastMouseY);
  }
}

document.addEventListener("mousemove", e => {
  if (IS_DRAGGING_COL) {
    hideTip();
    return;
  }
  lastMouseX = e.clientX;
  lastMouseY = e.clientY;
  if (tipEl.style.display === "block") positionTip(lastMouseX, lastMouseY);

  const el = e.target.closest("[data-tip-title], [data-cell-tip]");
  if (!el) {
    if (tipTarget) hideTip();
    return;
  }
  if (el === tipTarget) return;
  hideTip();
  tipTarget = el;
  if (tipTarget.dataset.tipInstant) {
    showTipFor(tipTarget);
  } else {
    const rawDelay = tipTarget.dataset.tipDelay;
    const delay = rawDelay !== undefined && rawDelay !== "" && Number.isFinite(Number(rawDelay))
      ? Math.max(0, Number(rawDelay))
      : 475;
    tipTimer = setTimeout(() => showTipFor(tipTarget), delay);
  }
});

document.documentElement.addEventListener("mouseleave", hideTip);
window.addEventListener("blur", hideTip);

document.addEventListener("mousedown", e => {
  hideTip();
  if (!e.target.closest("#nationPop") && !e.target.closest("#nationFilterBtn")) closeNationPop();
  if (!e.target.closest("#selectionPop, #rolePickerBtn, #positionFilterBtn, #afSkillsBtn")) closeSelectionPop();
  if (!e.target.closest("#savePop") && !e.target.closest("#saveDropBtn")) closeSavePop();
  if (!e.target.closest("#exportPop") && !e.target.closest("#exportDropBtn")) closeExportPop();
});
document.addEventListener("wheel", e => {
  hideTip();
  closeColCtxMenu();
  if (!e.target.closest("#nationPop")) closeNationPop();
  if (!e.target.closest("#selectionPop")) closeSelectionPop();
  if (!e.target.closest("#savePop")) closeSavePop();
  if (!e.target.closest("#exportPop")) closeExportPop();
}, { passive: true });
document.getElementById("tableWrap").addEventListener("scroll", () => {
  hideTip(); closeColCtxMenu(); closeNationPop(); closeSelectionPop(); closeSavePop(); closeExportPop();
  scheduleVirtualRows();
}, { passive: true });
document.addEventListener("keydown", e => {
  if (e.key === "Escape") {
    hideTip();
    const lb = document.getElementById("slideLightbox");
    if (lb && lb.classList.contains("open")) {
      closeSlideLightbox();
      return;
    }
    const selPop = document.getElementById("selectionPop");
    if (selPop && selPop.style.display === "block" && pickerKind === "skills") {
      closeSelectionPop();
      return;
    }
    closeColModal();
    closeSettingsModal();
    closeProfileModal();
    closeFilterModal();
    closeSetupModal();
    closeUpdatesModal();
    closeColCtxMenu();
    closeNationPop();
    closeSelectionPop();
    closeSavePop();
    closeExportPop();
    closeDrawer();
  } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") &&
      (document.getElementById("slideLightbox")?.classList.contains("open") ||
       (document.getElementById("setupModalBackdrop")?.classList.contains("open") && SETUP_STEP === 3)) &&
      !e.target.matches("input, textarea, select")) {
    e.preventDefault();
    stepGuideSlide(e.key === "ArrowRight" ? 1 : -1);
  }
});
document.addEventListener("click", e => {
  closeColCtxMenu();
  if (!e.target.closest("#nationPop") && !e.target.closest("#nationFilterBtn")) closeNationPop();
  if (!e.target.closest("#selectionPop, #rolePickerBtn, #positionFilterBtn, #afSkillsBtn")) closeSelectionPop();
  if (!e.target.closest("#savePop") && !e.target.closest("#saveDropBtn")) closeSavePop();
  if (!e.target.closest("#exportPop") && !e.target.closest("#exportDropBtn")) closeExportPop();
  if (document.getElementById("drawer").classList.contains("open")
      && !e.target.closest("#drawer")
      && !e.target.closest("#tbody tr[data-uid]")) {
    closeDrawer();
  }
});

let layoutResizeRaf = 0;
let lastObservedWrapW = 0;
let lastObservedWrapH = 0;
function scheduleTableRefit() {
  const tw = document.getElementById("tableWrap");
  const curW = tw ? tw.clientWidth : window.innerWidth;
  const curH = tw ? tw.clientHeight : window.innerHeight;
  const hChanged = Math.abs(curH - lastObservedWrapH) >= 8;
  if (hChanged) {
    lastObservedWrapH = curH;
    scheduleVirtualRows();
  }
  if (PREFS.fitMode === "auto" || layoutResizeRaf) return;
  if (Math.abs(curW - lastObservedWrapW) < 2) return;
  lastObservedWrapW = curW;
  layoutResizeRaf = requestAnimationFrame(() => {
    layoutResizeRaf = 0;
    if (STATE) renderTable();
  });
}
window.addEventListener("resize", scheduleTableRefit);
if (typeof ResizeObserver !== "undefined") {
  const tw = document.getElementById("tableWrap");
  if (tw) {
    lastObservedWrapW = tw.clientWidth;
    new ResizeObserver(scheduleTableRefit).observe(tw);
  }
}

const expDropBtn = document.getElementById("exportDropBtn");
if (expDropBtn) {
  expDropBtn.addEventListener("dragover", e => { e.preventDefault(); expDropBtn.classList.add("drag"); });
  expDropBtn.addEventListener("dragleave", () => expDropBtn.classList.remove("drag"));
  expDropBtn.addEventListener("drop", e => { e.preventDefault(); expDropBtn.classList.remove("drag"); handleExportFiles(e.dataTransfer.files); });
}

document.addEventListener("input", onPlayerFilterInput);
document.addEventListener("compositionstart", event => {
  if (event.target.matches(PLAYER_FILTER_INPUTS)) cancelFilterQuery();
});
document.addEventListener("compositionend", onPlayerFilterInput);
document.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229 &&
      filterQueryTimer !== null && event.target.matches(PLAYER_FILTER_INPUTS)) {
    event.preventDefault();
    runQuery();
  }
});
["fPos","fLimit"].forEach(id =>
  document.getElementById(id).addEventListener("change", () => { savePrefs(); runQuery(); })
);

window.addEventListener("focus", () => {
  if (STATE) refreshExports(true);
});

setInterval(async () => {
  try {
    const r = await fetch("/api/ping");
    if (r.ok) {
      const d = await r.json();
      if (typeof d.exp_ver === "number" && d.exp_ver > LAST_EXP_VER) {
        refreshExports(true);
      }
      if (typeof d.has_updates === "boolean") {
        setUpdatesIndicator(d.has_updates, d.update_count || 0);
      }
    }
  } catch (_) {}
}, 4000);
window.addEventListener("pagehide", () => {
  if (navigator.sendBeacon) navigator.sendBeacon("/api/tab_closing", JSON.stringify(pendingView || {}));
});

/* Cross-Platform Initialization, BepInEx Config & Video Guide Wizard */
let SETUP_STATE = null;
let SETUP_STEP = 1;
let SETUP_GUIDE_OS = "windows";

const SETUP_PATHS_GUIDES = {
  windows: `<strong>Windows default FM27 saves:</strong> <code>%USERPROFILE%\\Documents\\Sports Interactive\\Football Manager 27\\games</code> (or inside <code>OneDrive\\Documents\\...</code> if OneDrive backup is enabled).<br><strong>Self-contained CSV folder:</strong> kept inside <code>FMPY27\\logic\\exports</code> so moving the folder keeps everything working.`,
  macos: `<strong>macOS default FM27 saves:</strong> <code>~/Library/Application Support/Sports Interactive/Football Manager 27/games</code>.<br><strong>Tip:</strong> In Finder, press <code>Cmd+Shift+G</code> to jump straight into <code>~/Library/Application Support/</code>. CSV exports stay self-contained inside <code>FMPY27/logic/exports</code>.`,
  linux: `<strong>Linux (Steam / Proton) default FM27 saves:</strong> <code>~/.local/share/Steam/steamapps/compatdata/&lt;APPID&gt;/pfx/drive_c/users/steamuser/Documents/Sports Interactive/Football Manager 27/games</code> (also checked inside Flatpak Steam).<br><strong>Self-contained CSV folder:</strong> <code>FMPY27/logic/exports</code> — mapped automatically as <code>Z:\\...</code> for Proton's BepInEx config.`,
};

const SETUP_BEPINEX_GUIDES = {
  windows: `
    <ol class="setup-guide-list">
      <li>Select your FM27 install folder (contains <code>fm.exe</code>) and run <strong>Auto-Setup</strong> in the FMPY27 desktop Setup Wizard (or extract the official <strong>BepInEx 6 IL2CPP + FM View Exporter</strong> bundle next to <code>fm.exe</code>).</li>
      <li>Click <strong>Write Config</strong> to point <code>OutputFolder</code> to <code>logic/exports</code> and apply fast-scan tweaks (<code>RowsPerStep=400</code>, <code>CsvOnly</code>, <code>ScanColumns=false</code>, <code>FramesPerStep=1</code>).</li>
      <li>Launch FM27 once (first launch initializes BepInEx in ~1–2 min), select the 1-column Unique ID view, and press <strong>F8</strong>.</li>
    </ol>`,
  linux: `
    <ol class="setup-guide-list">
      <li>Point your FM27 folder to <code>steamapps/common/Football Manager 27</code> and install <strong>BepInEx 6 IL2CPP + FM View Exporter</strong> next to <code>fm.exe</code>.</li>
      <li>In Steam → FM27 → <em>Properties → General → Launch Options</em>, paste:<br>
        <span class="setup-cmd-row"><code>WINEDLLOVERRIDES="winhttp=n,b" %command%</code> <button type="button" class="mini-btn" onclick="copySetupText('WINEDLLOVERRIDES=&quot;winhttp=n,b&quot; %command%', 'Steam launch option')">Copy</button></span>
      </li>
      <li>Click <strong>Auto-Configure Exporter</strong> in Step 2 below — Wine's <code>Z:\\...</code> path to <code>logic/exports</code> is written automatically.</li>
    </ol>`,
  macos: `
    <ol class="setup-guide-list">
      <li><strong>Full <code>.fm</code> save scouting works 100% natively on macOS</strong> (Apple Silicon &amp; Intel) without any mod.</li>
      <li><strong>CrossOver / Whisky / Parallels (Windows FM27):</strong> point to your Windows FM27 folder containing <code>fm.exe</code>, add a <code>winhttp</code> override (<code>native,builtin</code>), then write the fast-scan config (mapped automatically to Wine's <code>Z:\\Users\\...</code>).</li>
      <li><strong>Native macOS FM27 (<code>.app</code>):</strong> FM View Exporter depends on Windows <code>user32.dll</code> hotkeys and cannot run inside the native macOS <code>.app</code> bundle — use native <code>.fm</code> save scouting or CrossOver/Whisky for in-game <code>F8</code> exports.</li>
    </ol>`,
};

function setSetupMsg(text, isErr = false) {
  const el = document.getElementById("setupMsg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "setup-msg" + (isErr ? " err" : "");
}

async function copySetupText(text, label) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    setSetupMsg(`${label} copied to clipboard.`);
  } catch (err) {
    setSetupMsg("Copy failed: " + err.message, true);
  }
}

function updateSetupHeaderBadge(setup) {
  const btn = document.getElementById("btnSetup");
  if (!btn || !setup) return;
  btn.classList.toggle("needs-setup", !setup.initialized);
}

function selectSetupGuideOs(osKey) {
  SETUP_GUIDE_OS = osKey || "windows";
  document.querySelectorAll(".setup-os-btn").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.os === SETUP_GUIDE_OS);
  });
  const pathHint = document.getElementById("setupPathsOsHint");
  if (pathHint) pathHint.innerHTML = SETUP_PATHS_GUIDES[SETUP_GUIDE_OS] || SETUP_PATHS_GUIDES.windows;
  const bepGuide = document.getElementById("setupBepinexOsGuide");
  if (bepGuide) bepGuide.innerHTML = SETUP_BEPINEX_GUIDES[SETUP_GUIDE_OS] || SETUP_BEPINEX_GUIDES.windows;
}

function updateSetupCfgPreview() {
  const pre = document.getElementById("setupCfgPreview");
  if (!pre || !SETUP_STATE) return;
  const hk = (document.getElementById("setupHotkey")?.value || "F8").trim() || "F8";
  const outFolder = SETUP_STATE.exports_dir?.bepinex_output_folder || SETUP_STATE.exports_dir?.resolved || "";
  pre.textContent = [
    "[Export]",
    "CsvStyle = English",
    `OutputFolder = ${outFolder}`,
    "FilePrefix = ",
    "Timestamp = true",
    "Formats = CsvOnly",
    "ScanColumns = false",
    "FramesPerStep = 1",
    "RowsPerStep = 400",
    "",
    "[Hotkeys]",
    `Export = ${hk}`,
    "Diagnose = F10",
  ].join("\n");
}

/* Annotated 6-Step Visual CSV Export Guide (1920x1080 SVG vector callouts) */
let GUIDE_SLIDE_IDX = 0;

const SLIDE_PALETTE = {
  red:   { stroke: "#ff5a65", fill: "rgba(255,90,101,0.16)", badge: "#e53945" },
  amber: { stroke: "#f5b83d", fill: "rgba(245,184,61,0.14)", badge: "#d99316" },
  green: { stroke: "#3fb950", fill: "rgba(63,185,80,0.16)",  badge: "#2ea043" },
  blue:  { stroke: "#58a6ff", fill: "rgba(88,166,255,0.16)", badge: "#2f81f7" },
};

const GUIDE_SLIDES = [
  {
    index: 1,
    pill: "1. The Problem",
    title: "Step 1 of 6 · Why You Must NOT Export the Default View (>10k & 13 Columns)",
    caption: "<strong>Don't press F8 on the default Overview table!</strong> Two problems here: (1) <strong>39,146 Players Found (First 10000 Shown)</strong> — FM27 caps the visible table at 10,000 rows, so exporting now silently drops ~29,000 players; (2) <strong>13 bloated columns</strong> slow BepInEx down and waste space even though FMPY27 already reads every attribute, CA/PA, hidden stat, wage &amp; value directly from your <code>.fm</code> save. Start by clicking <strong>Overview ▾</strong>.",
    boxes: [
      { x: 32, y: 190, w: 382, h: 38, color: "red" },
      { x: 86, y: 229, w: 1790, h: 28, color: "amber" },
      { x: 1732, y: 184, w: 158, h: 46, color: "green" },
    ],
    arrows: [
      { x1: 222, y1: 345, x2: 222, y2: 235, color: "red" },
      { x1: 945, y1: 420, x2: 945, y2: 264, color: "amber" },
      { x1: 1805, y1: 345, x2: 1810, y2: 237, color: "green" },
    ],
    cards: [
      { num: 1, x: 42, y: 345, w: 545, h: 176, color: "red",
        title: "FM27 caps tables at 10,000 rows!",
        lines: ["Exporting while over 10,000 players", "are listed cuts off everyone past", "#10,000. We'll slice <10k in Steps 4–6."] },
      { num: 2, x: 625, y: 420, w: 645, h: 198, color: "amber",
        title: "Too many columns = slow & bloated",
        lines: ["FMPY27 already reads every stat,", "hidden trait, CA/PA, wage & value from", "your .fm save. Exporting 13 columns is", "slow and risky — we only need 1 (UID)!"] },
      { num: 3, x: 1315, y: 345, w: 560, h: 156, color: "green",
        title: "Click Overview ▾ first",
        lines: ["Open the view menu to replace all 13", "columns with a single Unique ID column."] },
    ],
  },
  {
    index: 2,
    pill: "2. Import View",
    title: "Step 2 of 6 · Switch to a 1-Column Unique ID View",
    caption: "In the <strong>Overview ▾</strong> dropdown: click <strong>Import View...</strong> to load our bundled 1-column view (<code>FOREXPORTPLAYERDATABASEUIDONLY.fmf</code> — click <em>Install 1-Column FM27 View</em> above first!), OR click <strong>Create Copy Of Current View...</strong> and remove every column except <strong>Unique ID</strong>.",
    boxes: [
      { x: 1584, y: 611, w: 296, h: 36, color: "blue", dashed: true },
      { x: 1584, y: 714, w: 296, h: 36, color: "green" },
    ],
    arrows: [
      { x1: 1480, y1: 545, x2: 1576, y2: 626, color: "blue" },
      { x1: 1480, y1: 732, x2: 1576, y2: 732, color: "green" },
    ],
    cards: [
      { num: 1, x: 775, y: 435, w: 705, h: 185, color: "blue",
        title: "Option B · Build 1-column view manually",
        lines: ["Click 'Create Copy Of Current View...',", "delete every column except Unique ID,", "and save. Only 1 column (UID) is needed!"] },
      { num: 2, x: 775, y: 655, w: 705, h: 195, color: "green",
        title: "Option A · Click Import View... (Fastest)",
        lines: ["Click 'Install 1-Column FM27 View' above", "once, then click Import View... here to", "load our ready-made 1-column UID view!"] },
    ],
  },
  {
    index: 3,
    pill: "3. Load UID View",
    title: "Step 3 of 6 · Select FOREXPORTPLAYERDATABASEUIDONLY & Click Load",
    caption: "Select <strong>FOREXPORTPLAYERDATABASEUIDONLY</strong> in your Local views list and click <strong>✓ Load</strong>. This view displays <strong>only 1 column (Unique ID)</strong> so FM View Exporter runs with <code>ScanColumns = false</code> at maximum speed and creates tiny KB files.",
    boxes: [
      { x: 418, y: 361, w: 522, h: 49, color: "green" },
      { x: 1412, y: 920, w: 96, h: 48, color: "green" },
    ],
    arrows: [
      { x1: 675, y1: 520, x2: 675, y2: 418, color: "green" },
      { x1: 1455, y1: 865, x2: 1460, y2: 912, color: "green" },
    ],
    cards: [
      { num: 1, x: 420, y: 520, w: 545, h: 185, color: "green",
        title: "Select FOREXPORTPLAYERDATABASEUIDONLY",
        lines: ["Minimal 1-column Unique ID view.", "Zero horizontal scrolling, tiny CSV", "files, and fast, reliable exports."] },
      { num: 2, x: 990, y: 710, w: 520, h: 155, color: "green",
        title: "Click ✓ Load",
        lines: ["Applies the 1-column Unique ID view", "to your Player Database table."] },
    ],
  },
  {
    index: 4,
    pill: "4. Filter <10k",
    title: "Step 4 of 6 · 1-Column View Loaded — Now Click Edit Search to Get Under 10,000",
    caption: "Awesome — only the single <strong>Unique ID</strong> column is shown (view pill says <code>Copy of 10 ▾</code>). However, the search still matches <strong>39,146 players (First 10000 Shown)</strong>. Set <strong>Player's interest</strong> if desired (e.g. Transfer / Loan interest) and click <strong>Edit Search</strong> to filter the list below <strong>10,000</strong>.",
    boxes: [
      { x: 86, y: 228, w: 86, h: 26, color: "green" },
      { x: 32, y: 190, w: 382, h: 38, color: "red" },
      { x: 1474, y: 188, w: 246, h: 42, color: "blue", dashed: true },
      { x: 1776, y: 127, w: 114, h: 42, color: "green" },
    ],
    arrows: [
      { x1: 130, y1: 360, x2: 128, y2: 262, color: "green" },
      { x1: 625, y1: 390, x2: 408, y2: 233, color: "red" },
      { x1: 1595, y1: 360, x2: 1595, y2: 238, color: "blue" },
      { x1: 1830, y1: 360, x2: 1833, y2: 177, color: "green" },
    ],
    cards: [
      { num: 1, x: 46, y: 360, w: 540, h: 176, color: "green",
        title: "1-column Unique ID view active!",
        lines: ["Only numeric player Unique IDs are", "shown — ready for lightning-fast,", "zero-cutoff BepInEx CSV exports."] },
      { num: 2, x: 625, y: 360, w: 575, h: 176, color: "red",
        title: "Still over 10,000 players!",
        lines: ["Don't export yet — FM27 hides every", "player past row 10,000 until you", "narrow the search below 10,000."] },
      { num: 3, x: 1240, y: 360, w: 635, h: 198, color: "green",
        title: "Click Edit Search (and Player's interest)",
        lines: ["Set Player's interest (Transfer / Loan)", "if scouting realistic targets, then click", "Edit Search to split into <10k slices!"] },
    ],
  },
  {
    index: 5,
    pill: "5. Slice Search",
    title: "Step 5 of 6 · Slice by Position or Age (<10,000) & Click Apply",
    caption: "Add a clean slice condition — like a <strong>Position</strong> (e.g. <code>D (C)</code>) or <strong>Age</strong> range (e.g. 15–21, 22–26, 27+) — so the result drops under <strong>10,000</strong>. Skip attribute filters here so FMPY27 can rank everyone from your <code>.fm</code> save, then click <strong>✓ Apply</strong>.",
    boxes: [
      { x: 66, y: 294, w: 296, h: 200, color: "green" },
      { x: 404, y: 456, w: 338, h: 108, color: "blue", dashed: true },
      { x: 1796, y: 1006, w: 96, h: 46, color: "green" },
    ],
    arrows: [
      { x1: 825, y1: 425, x2: 370, y2: 438, color: "green" },
      { x1: 825, y1: 505, x2: 750, y2: 505, color: "blue" },
      { x1: 1790, y1: 910, x2: 1842, y2: 998, color: "green" },
    ],
    cards: [
      { num: 1, x: 825, y: 325, w: 715, h: 222, color: "green",
        title: "Slice by Position or Age to stay <10,000",
        lines: ["Example: pick D (C) on the pitch, or split", "Age into brackets (15–21, 22–26, 27+).", "Don't add attribute filters here — let", "FMPY27 score everyone cleanly!"] },
      { num: 2, x: 1135, y: 770, w: 655, h: 176, color: "green",
        title: "Click ✓ Apply",
        lines: ["Runs this <10,000 slice. Export multiple", "slices and merge them all together inside", "FMPY27's Import CSV dropdown!"] },
    ],
  },
  {
    index: 6,
    pill: "6. Press F8 & Merge",
    title: "Step 6 of 6 · Under 10,000 & 1 Column — Press F8 to Export!",
    caption: "<strong>6,909 Players Found</strong> — <code>(First 10000 Shown)</code> is gone, meaning 100% of matching players are in the table! Press <strong>F8</strong> (or <strong>F9</strong>) and keep <strong>hands off mouse &amp; keyboard</strong> until scrolling stops. Your CSV lands directly inside <code>FMPY27/logic/exports</code> and appears live in <strong>Import CSV</strong>. Need more slices? Click <strong>Edit Search (1)</strong>, export the next slice, then <strong>Ctrl+Click / checkboxes → Apply Selected</strong> in Import CSV to merge them!",
    boxes: [
      { x: 32, y: 190, w: 412, h: 38, color: "green" },
      { x: 1756, y: 127, w: 134, h: 42, color: "blue" },
    ],
    arrows: [
      { x1: 235, y1: 330, x2: 235, y2: 235, color: "green" },
      { x1: 1822, y1: 310, x2: 1822, y2: 177, color: "blue" },
    ],
    cards: [
      { num: 1, x: 46, y: 330, w: 575, h: 176, color: "green",
        title: "Under 10,000 — 100% of players shown!",
        lines: ["'(First 10000 Shown)' is gone, so zero", "players will be missed when BepInEx", "exports this 1-column Unique ID list."] },
      { num: 2, x: 500, y: 565, w: 920, h: 202, color: "green",
        title: "Press F8 (or F9) now — hands off mouse & keyboard!",
        lines: ["FM View Exporter auto-scrolls from top to bottom and saves a tiny CSV", "straight into FMPY27/logic/exports/ (appears live in Import CSV).", "Wait until scrolling finishes (or 'Export fertig' in BepInEx/LogOutput.log)."] },
      { num: 3, x: 1245, y: 310, w: 630, h: 198, color: "blue",
        title: "Want more positions or age slices?",
        lines: ["Click Edit Search (1) for the next slice,", "press F8 again, then Ctrl+Click / check", "boxes in Import CSV → Apply Selected", "to merge all slices into one pool!"] },
    ],
  },
];

function svgEsc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function buildSlideOverlaySvg(slide, idPrefix) {
  const defs = [
    `<filter id="${idPrefix}Shadow" x="-10%" y="-10%" width="120%" height="120%">`,
    `  <feDropShadow dx="0" dy="6" stdDeviation="8" flood-color="#000" flood-opacity="0.72"/>`,
    `</filter>`,
    ...Object.entries(SLIDE_PALETTE).map(([name, pal]) =>
      `<marker id="${idPrefix}Arr_${name}" viewBox="0 0 12 12" refX="9" refY="6" markerWidth="7" markerHeight="7" orient="auto-start-reverse">` +
      `<path d="M 1 1 L 11 6 L 1 11 z" fill="${pal.stroke}" stroke="#05080f" stroke-width="1.2"/>` +
      `</marker>`
    ),
  ].join("");

  const boxesHtml = (slide.boxes || []).map(b => {
    const pal = SLIDE_PALETTE[b.color] || SLIDE_PALETTE.green;
    const dash = b.dashed ? ` stroke-dasharray="12 8"` : "";
    return (
      `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="9" fill="${pal.fill}" stroke="#05080f" stroke-width="9"${dash}/>` +
      `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="9" fill="none" stroke="${pal.stroke}" stroke-width="4.5"${dash}/>`
    );
  }).join("");

  const arrowsHtml = (slide.arrows || []).map(a => {
    const pal = SLIDE_PALETTE[a.color] || SLIDE_PALETTE.green;
    return (
      `<line x1="${a.x1}" y1="${a.y1}" x2="${a.x2}" y2="${a.y2}" stroke="#05080f" stroke-width="11" stroke-linecap="round"/>` +
      `<line x1="${a.x1}" y1="${a.y1}" x2="${a.x2}" y2="${a.y2}" stroke="${pal.stroke}" stroke-width="5.5" stroke-linecap="round" marker-end="url(#${idPrefix}Arr_${a.color})"/>`
    );
  }).join("");

  const cardsHtml = (slide.cards || []).map(c => {
    const pal = SLIDE_PALETTE[c.color] || SLIDE_PALETTE.green;
    const badgeX = c.x + 30;
    const badgeY = c.y + 34;
    const titleX = c.x + 58;
    const titleY = c.y + 42;
    const bodyLines = (c.lines || []).map((ln, idx) =>
      `<text x="${c.x + 22}" y="${c.y + 84 + idx * 31}" fill="#dce6f4" font-size="22" font-family="Segoe UI, -apple-system, sans-serif">${svgEsc(ln)}</text>`
    ).join("");
    return (
      `<g filter="url(#${idPrefix}Shadow)">` +
      `<rect x="${c.x}" y="${c.y}" width="${c.w}" height="${c.h}" rx="14" fill="rgba(10,15,24,0.94)" stroke="${pal.stroke}" stroke-width="3.5"/>` +
      `<circle cx="${badgeX}" cy="${badgeY}" r="18" fill="${pal.badge}"/>` +
      `<text x="${badgeX}" y="${badgeY + 8}" text-anchor="middle" fill="#fff" font-size="22" font-weight="700" font-family="Segoe UI, -apple-system, sans-serif">${c.num}</text>` +
      `<text x="${titleX}" y="${titleY}" fill="#ffffff" font-size="25" font-weight="700" font-family="Segoe UI, -apple-system, sans-serif">${svgEsc(c.title)}</text>` +
      bodyLines +
      `</g>`
    );
  }).join("");

  return `<defs>${defs}</defs>${boxesHtml}${arrowsHtml}${cardsHtml}`;
}

function renderGuideSlide(idx = GUIDE_SLIDE_IDX) {
  GUIDE_SLIDE_IDX = ((Number(idx) % GUIDE_SLIDES.length) + GUIDE_SLIDES.length) % GUIDE_SLIDES.length;
  const slide = GUIDE_SLIDES[GUIDE_SLIDE_IDX];
  const imgUrl = `/api/guide_slide/${slide.index}`;

  const pillsEl = document.getElementById("slidePills");
  if (pillsEl) {
    pillsEl.innerHTML = GUIDE_SLIDES.map((s, i) =>
      `<button type="button" class="slide-pill ${i === GUIDE_SLIDE_IDX ? "active" : ""}" onclick="renderGuideSlide(${i})">${esc(s.pill)}</button>`
    ).join("");
  }

  const hdr = document.getElementById("slideHeaderTitle");
  if (hdr) hdr.textContent = slide.title;
  const cap = document.getElementById("slideCaption");
  if (cap) cap.innerHTML = slide.caption;
  const img = document.getElementById("guideSlideImg");
  if (img && img.getAttribute("src") !== imgUrl) img.setAttribute("src", imgUrl);
  const svg = document.getElementById("guideSlideSvg");
  if (svg) svg.innerHTML = buildSlideOverlaySvg(slide, "gs");

  const lb = document.getElementById("slideLightbox");
  if (lb && lb.classList.contains("open")) {
    const slbTitle = document.getElementById("slbTitle");
    if (slbTitle) slbTitle.textContent = slide.title;
    const slbCap = document.getElementById("slbCaption");
    if (slbCap) slbCap.innerHTML = slide.caption;
    const slbImg = document.getElementById("slbImg");
    if (slbImg && slbImg.getAttribute("src") !== imgUrl) slbImg.setAttribute("src", imgUrl);
    const slbSvg = document.getElementById("slbSvg");
    if (slbSvg) slbSvg.innerHTML = buildSlideOverlaySvg(slide, "lb");
  }
}

function stepGuideSlide(delta) {
  renderGuideSlide(GUIDE_SLIDE_IDX + delta);
}

function openSlideLightbox() {
  const lb = document.getElementById("slideLightbox");
  if (!lb) return;
  lb.classList.add("open");
  renderGuideSlide(GUIDE_SLIDE_IDX);
}

function closeSlideLightbox() {
  document.getElementById("slideLightbox")?.classList.remove("open");
}

async function installUidViewAction() {
  const gamesDir = document.getElementById("setupGamesDir")?.value?.trim() || "";
  try {
    const res = await api("/api/setup/install_view", { games_dir: gamesDir });
    renderSetupModal(res.setup, { preserveInputs: true });
    setSetupMsg(`Installed 1-column FM27 view to ${res.installed_path}`);
  } catch (err) {
    setSetupMsg("View install failed: " + err.message, true);
  }
}

function renderSetupModal(setup, { preserveInputs = false } = {}) {
  if (!setup) return;
  SETUP_STATE = setup;
  updateSetupHeaderBadge(setup);

  const osPill = document.getElementById("setupOsPill");
  if (osPill) osPill.textContent = `Detected: ${setup.os_label}`;
  if (!preserveInputs) selectSetupGuideOs(setup.os_key || "windows");

  const gamesInput = document.getElementById("setupGamesDir");
  const exportsInput = document.getElementById("setupExportsDir");
  const faceInput = document.getElementById("setupFacepackDir");
  const fmInput = document.getElementById("setupFmGameDir");
  const hkInput = document.getElementById("setupHotkey");
  if (!preserveInputs) {
    if (gamesInput) gamesInput.value = setup.games_dir.raw || setup.games_dir.resolved || "";
    if (exportsInput) exportsInput.value = setup.exports_dir.raw || setup.exports_dir.default_rel || "logic/exports";
    if (faceInput) faceInput.value = setup.facepack?.raw || setup.facepack?.resolved || "";
    if (fmInput) fmInput.value = setup.bepinex.fm_game_dir_raw || setup.bepinex.fm_game_dir || "";
    if (hkInput) hkInput.value = setup.bepinex.hotkey || "F8";
  }

  const gamesStatus = document.getElementById("setupGamesStatus");
  if (gamesStatus) {
    if (setup.games_dir.exists) {
      const n = setup.games_dir.save_count || 0;
      gamesStatus.textContent = `Found ${n} .fm save${n === 1 ? "" : "s"}`;
      gamesStatus.className = n > 0 ? "pill ok" : "pill warn";
    } else {
      gamesStatus.textContent = "Folder not found yet";
      gamesStatus.className = "pill warn";
    }
  }
  const gamesRes = document.getElementById("setupGamesResolved");
  if (gamesRes) gamesRes.textContent = setup.games_dir.resolved || "";

  const expStatus = document.getElementById("setupExportsStatus");
  if (expStatus) {
    const cnt = setup.exports_dir.export_count || 0;
    expStatus.textContent = setup.exports_dir.is_self_contained
      ? `Self-Contained · ${cnt} file${cnt === 1 ? "" : "s"}`
      : `Custom · ${cnt} file${cnt === 1 ? "" : "s"}`;
    expStatus.className = setup.exports_dir.is_self_contained ? "pill ok" : "pill warn";
  }
  const expRes = document.getElementById("setupExportsResolved");
  if (expRes) expRes.textContent = setup.exports_dir.resolved || "";

  const fp = setup.facepack || {};
  const fpStatus = document.getElementById("setupFacepackStatus");
  if (fpStatus) {
    if (!fp.enabled) {
      fpStatus.textContent = "Optional · Disabled";
      fpStatus.className = "pill";
    } else if (fp.exists) {
      fpStatus.textContent = "✓ Facepack Linked";
      fpStatus.className = "pill ok";
    } else {
      fpStatus.textContent = "Folder Not Found";
      fpStatus.className = "pill warn";
    }
  }
  const fpResRow = document.getElementById("setupFacepackResolvedRow");
  const fpRes = document.getElementById("setupFacepackResolved");
  if (fpResRow && fpRes) {
    fpResRow.hidden = !fp.enabled;
    fpRes.textContent = fp.resolved || fp.raw || "";
  }
  syncSettingsFacepackUI(fp.raw || "");

  const setCheck = (id, ok, yesText, noText) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = ok ? `✓ ${yesText}` : `○ ${noText}`;
    el.className = ok ? "pill ok" : "pill warn";
  };
  setCheck("chkFmDir", setup.bepinex.fm_exists, "FM27 Folder", "FM27 Folder");
  setCheck("chkBepDir", setup.bepinex.has_bepinex, "BepInEx", "BepInEx Missing");
  setCheck("chkPlugin", setup.bepinex.has_plugin, "FMViewExporter", "Plugin Missing");
  setCheck("chkCfgSync", setup.bepinex.cfg_matches_exports, "Config Synced", "Config Pending");
  updateSetupCfgPreview();

  const uv = setup.uid_view || {};
  const uvStatus = document.getElementById("setupUidViewStatus");
  if (uvStatus) {
    uvStatus.textContent = uv.installed ? "✓ Installed in FM27 Views" : "○ Not Installed Yet";
    uvStatus.className = uv.installed ? "pill ok" : "pill warn";
  }
  const viewsDirEl = document.getElementById("setupViewsDir");
  if (viewsDirEl) viewsDirEl.textContent = uv.views_dir || "";
  const installBtn = document.getElementById("btnInstallUidView");
  if (installBtn) {
    installBtn.disabled = !uv.bundled;
    installBtn.textContent = uv.installed ? "Reinstall 1-Column View" : "Install 1-Column View";
  }
  renderGuideSlide(GUIDE_SLIDE_IDX);
}

function setSetupStep(step) {
  SETUP_STEP = Math.max(1, Math.min(3, Number(step) || 1));
  for (let i = 1; i <= 3; i++) {
    document.getElementById(`setupTab${i}`)?.classList.toggle("active", i === SETUP_STEP);
    document.getElementById(`setupPane${i}`)?.classList.toggle("active", i === SETUP_STEP);
  }
  const prev = document.getElementById("btnSetupPrev");
  const next = document.getElementById("btnSetupNext");
  if (prev) prev.style.display = SETUP_STEP > 1 ? "" : "none";
  if (next) next.style.display = SETUP_STEP < 3 ? "" : "none";
  if (SETUP_STEP === 3) renderGuideSlide(GUIDE_SLIDE_IDX);
}

function stepSetupWizard(delta) {
  setSetupStep(SETUP_STEP + delta);
}

async function refreshSetupStatus(notify = false) {
  try {
    const setup = await api("/api/setup");
    renderSetupModal(setup, { preserveInputs: notify });
  } catch (err) {
    if (notify) setSetupMsg("Check failed: " + err.message, true);
  }
}

async function openSetupModal(step = 1) {
  setSetupMsg("");
  if (SETUP_STATE) renderSetupModal(SETUP_STATE);
  setSetupStep(step);
  document.getElementById("setupModalBackdrop")?.classList.add("open");
  await refreshSetupStatus(false);
}

function closeSetupModal() {
  closeSlideLightbox();
  const img = document.getElementById("setupSlideImg");
  if (img) img.removeAttribute("src");
  document.getElementById("setupModalBackdrop")?.classList.remove("open");
}

async function autoDetectSetupPath(kind) {
  if (!SETUP_STATE) return;
  if (kind === "games_dir") {
    const val = SETUP_STATE.games_dir?.detected_default || "";
    const inp = document.getElementById("setupGamesDir");
    if (inp) inp.value = val;
    if (val) await saveSetupPathText("games_dir", val);
    else setSetupMsg("Could not auto-detect saves folder.", true);
  } else if (kind === "fm_game_dir") {
    const val = SETUP_STATE.bepinex?.detected_fm_game_dir || "";
    const inp = document.getElementById("setupFmGameDir");
    if (inp) inp.value = val;
    if (val) await saveSetupPathText("fm_game_dir", val);
    else setSetupMsg("FM27 install folder not found in standard Steam paths — click Browse.", true);
  }
}

async function saveSetupPathText(kind, rawVal) {
  const val = String(rawVal || "").trim();
  try {
    const saved = await api("/api/setup/save", { [kind]: val });
    renderSetupModal(saved.setup);
    if (saved.state) {
      if (STATE?.files) STATE.files = saved.state.files;
      if (STATE?.config && kind === "facepack_dir") STATE.config.facepack_dir = val;
      renderSaveOptions(saved.state.files?.saves || [], STATE?.save || null);
    }
    if (kind === "facepack_dir") {
      syncSettingsFacepackUI(val);
      if (ACTIVE_DRAWER_PLAYER && document.getElementById("drawer")?.classList.contains("open")) {
        openPlayer(ACTIVE_DRAWER_PLAYER.uid, true);
      }
      setSetupMsg(val ? "Facepack folder linked." : "Facepack disabled (optional).");
    } else {
      setSetupMsg("Folder updated.");
    }
  } catch (err) {
    setSetupMsg("Save error: " + err.message, true);
  }
}

async function browseSetupFolder(kind) {
  const inputMap = {
    games_dir: "setupGamesDir",
    fm_game_dir: "setupFmGameDir",
    exports_dir: "setupExportsDir",
    facepack_dir: "setupFacepackDir",
  };
  const inp = document.getElementById(inputMap[kind]);
  const initial = inp?.value?.trim() || "";
  setSetupMsg("Waiting for folder picker...");
  try {
    const res = await api("/api/setup/browse_dir", { kind, initial_dir: initial });
    if (res.path && inp) {
      inp.value = res.path;
      await saveSetupPathText(kind, res.path);
    } else {
      setSetupMsg("");
    }
  } catch (err) {
    setSetupMsg("Folder picker error: " + err.message, true);
  }
}

async function clearSetupFacepack() {
  const inp = document.getElementById("setupFacepackDir");
  if (inp) inp.value = "";
  await saveSetupPathText("facepack_dir", "");
}

async function resetSetupExportsDefault() {
  const inp = document.getElementById("setupExportsDir");
  if (inp) inp.value = "logic/exports";
  try {
    const saved = await api("/api/setup/save", { exports_dir: "logic/exports" });
    renderSetupModal(saved.setup);
    await refreshExports(true);
    setSetupMsg("Reset to self-contained logic/exports.");
  } catch (err) {
    setSetupMsg("Error: " + err.message, true);
  }
}

function copySetupExportsPath() {
  const txt = SETUP_STATE?.exports_dir?.bepinex_output_folder || SETUP_STATE?.exports_dir?.resolved || "";
  if (txt) copySetupText(txt, "CSV exports path");
}

function copyRecommendedCfg() {
  const txt = document.getElementById("setupCfgPreview")?.textContent || "";
  if (txt) copySetupText(txt, "FM View Exporter config");
}

async function writeBepinexConfigAction() {
  const fmGameDir = document.getElementById("setupFmGameDir")?.value?.trim() || "";
  const exportsDir = document.getElementById("setupExportsDir")?.value?.trim() || "logic/exports";
  const hotkey = document.getElementById("setupHotkey")?.value?.trim() || "F8";
  if (!fmGameDir) {
    setSetupMsg("Pick your Football Manager 27 game folder first.", true);
    return;
  }
  try {
    const res = await api("/api/setup/write_bepinex_cfg", {
      fm_game_dir: fmGameDir,
      exports_dir: exportsDir,
      hotkey,
    });
    renderSetupModal(res.setup);
    setSetupMsg(`Auto-configured exporter: ${res.cfg_path}`);
  } catch (err) {
    setSetupMsg(err.message, true);
  }
}

async function openSetupFolder(target) {
  try {
    const path = target === "fm_game" ? (document.getElementById("setupFmGameDir")?.value?.trim() || "") : "";
    await api("/api/setup/open_folder", { target, path });
  } catch (err) {
    if (target === "weighings") showSettingsError(err);
    else setSetupMsg("Could not open folder: " + err.message, true);
  }
}

async function finishSetupWizard() {
  const faceVal = document.getElementById("setupFacepackDir")?.value?.trim() || "";
  const payload = {
    games_dir: document.getElementById("setupGamesDir")?.value?.trim() || "",
    exports_dir: document.getElementById("setupExportsDir")?.value?.trim() || "logic/exports",
    facepack_dir: faceVal,
    fm_game_dir: document.getElementById("setupFmGameDir")?.value?.trim() || "",
    bepinex_hotkey: document.getElementById("setupHotkey")?.value?.trim() || "F8",
    initialized: true,
    auto_install_view: true,
  };
  try {
    const res = await api("/api/setup/save", payload);
    renderSetupModal(res.setup);
    if (res.state) {
      if (STATE?.files) STATE.files = res.state.files;
      if (STATE?.config) STATE.config.facepack_dir = faceVal;
      renderSaveOptions(res.state.files?.saves || [], STATE?.save || null);
    }
    syncSettingsFacepackUI(faceVal);
    await refreshExports(true);
    closeSetupModal();
    const viewNote = res.setup?.uid_view?.installed ? " & 1-column FM27 view installed" : "";
    document.getElementById("statusLine").textContent = `Setup saved${viewNote} — ready to scout!`;
  } catch (err) {
    setSetupMsg("Save failed: " + err.message, true);
  }
}

async function skipSetupWizard() {
  try {
    const res = await api("/api/setup/save", { initialized: true });
    renderSetupModal(res.setup);
  } catch (_) {}
  closeSetupModal();
}

/* Bloat-Free Manual Update Checker (GitHub Release + PyPI Libraries) */
let UPDATES_STATE = null;

function setUpdatesIndicator(hasUpdates, count = 0) {
  const btn = document.getElementById("btnUpdates");
  const dot = document.getElementById("updatesDot");
  if (btn) btn.classList.toggle("has-updates", Boolean(hasUpdates));
  if (dot) {
    dot.hidden = !hasUpdates;
    dot.title = hasUpdates ? `${count || 1} optional update(s) available` : "";
  }
}

function renderUpdatesModal(upd) {
  if (!upd) return;
  UPDATES_STATE = upd;
  setUpdatesIndicator(Boolean(upd.has_updates), upd.update_count || 0);

  const overall = document.getElementById("updOverallPill");
  if (overall) {
    if (upd.checking) {
      overall.textContent = "Checking...";
      overall.className = "pill";
    } else if (upd.has_updates) {
      overall.textContent = `${upd.update_count} Update${upd.update_count === 1 ? "" : "s"} Available`;
      overall.className = "pill ok";
    } else if (upd.checked) {
      overall.textContent = "Everything Up to Date";
      overall.className = "pill ok";
    } else {
      overall.textContent = "Manual · Never Forced";
      overall.className = "pill";
    }
  }

  const app = upd.app || {};
  const appBadge = document.getElementById("updAppStatus");
  if (appBadge) {
    const labelMap = {
      update_available: ["Update Available", "pill ok"],
      up_to_date: ["Up to Date", "pill ok"],
      placeholder: ["GitHub Placeholder", "pill"],
      no_releases: ["No Releases Yet", "pill"],
      offline: ["Offline / Skipped", "pill warn"],
      error: ["Check Failed", "pill warn"],
      unchecked: ["Not Checked", "pill"],
    };
    const [txt, cls] = labelMap[app.status] || ["Ready", "pill"];
    appBadge.textContent = txt;
    appBadge.className = cls;
  }
  const appCur = document.getElementById("updAppCur");
  if (appCur) appCur.textContent = app.current_version ? `v${app.current_version}` : "-";
  const appLat = document.getElementById("updAppLatest");
  if (appLat) appLat.textContent = app.latest_version ? `v${app.latest_version}` : (app.configured ? "—" : "Placeholder");
  const appMsg = document.getElementById("updAppMsg");
  if (appMsg) appMsg.textContent = app.message || "";
  const appLink = document.getElementById("updAppLink");
  if (appLink) {
    if (app.release_url) {
      appLink.href = app.release_url;
      appLink.hidden = false;
    } else {
      appLink.hidden = true;
    }
  }
  const appNotes = document.getElementById("updAppNotes");
  if (appNotes) {
    if (app.release_notes) {
      appNotes.textContent = app.release_notes;
      appNotes.hidden = false;
    } else {
      appNotes.hidden = true;
    }
  }

  const libs = upd.libraries || [];
  const outdated = libs.filter(l => l.update_available).map(l => l.name);
  const allBtn = document.getElementById("btnUpgradeAllLibs");
  if (allBtn) allBtn.hidden = outdated.length === 0;

  const listEl = document.getElementById("updLibList");
  if (listEl) {
    listEl.innerHTML = libs.map(lib => {
      const badgeCls = lib.update_available ? "pill warn" : (lib.status === "up_to_date" ? "pill ok" : "pill");
      const badgeTxt = lib.update_available ? "Update Available" : (lib.status === "up_to_date" ? "Up to Date" : (lib.status === "offline" ? "Offline" : "Ready"));
      const updBtn = lib.update_available
        ? `<button type="button" class="mini-btn primary" onclick="upgradeLibrariesAction(['${esc(lib.name)}'])">Update</button>`
        : "";
      return `<div class="upd-lib-row">
        <div>
          <strong>${esc(lib.name)}</strong>
          <span class="upd-lib-ver"> · installed ${esc(lib.installed || "—")}${lib.latest ? ` · latest ${esc(lib.latest)}` : ""}</span>
        </div>
        <div class="group">
          <span class="${badgeCls}">${esc(badgeTxt)}</span>
          ${updBtn}
        </div>
      </div>`;
    }).join("");
  }

  const restartEl = document.getElementById("updRestartNote");
  if (restartEl) restartEl.hidden = !upd.restart_recommended;

  const meta = document.getElementById("updMetaLine");
  if (meta) {
    if (upd.checking) meta.textContent = "Checking GitHub & PyPI...";
    else if (upd.checked_at) meta.textContent = `Last checked: ${new Date(upd.checked_at * 1000).toLocaleTimeString()} (manual only — never forced)`;
    else meta.textContent = "Checked once on launch (manual only — never forced)";
  }
}

async function openUpdatesModal() {
  document.getElementById("updateModalBackdrop")?.classList.add("open");
  if (UPDATES_STATE) renderUpdatesModal(UPDATES_STATE);
  try {
    const upd = await api("/api/updates");
    renderUpdatesModal(upd);
    if (!upd.checked && !upd.checking) {
      await manualCheckUpdates();
    }
  } catch (_) {}
}

function closeUpdatesModal() {
  document.getElementById("updateModalBackdrop")?.classList.remove("open");
}

async function manualCheckUpdates() {
  const btn = document.getElementById("btnCheckUpdatesNow");
  if (btn) btn.disabled = true;
  if (UPDATES_STATE) renderUpdatesModal({ ...UPDATES_STATE, checking: true });
  try {
    const upd = await api("/api/updates/check", {});
    renderUpdatesModal(upd);
  } catch (err) {
    const meta = document.getElementById("updMetaLine");
    if (meta) meta.textContent = "Check error: " + err.message;
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function upgradeLibrariesAction(pkgList) {
  const targets = Array.isArray(pkgList) && pkgList.length
    ? pkgList
    : (UPDATES_STATE?.libraries || []).filter(l => l.update_available).map(l => l.name);
  if (!targets.length) return;
  const meta = document.getElementById("updMetaLine");
  const allBtn = document.getElementById("btnUpgradeAllLibs");
  const checkBtn = document.getElementById("btnCheckUpdatesNow");
  if (allBtn) allBtn.disabled = true;
  if (checkBtn) checkBtn.disabled = true;
  if (meta) meta.textContent = `Updating ${targets.join(", ")} (--no-cache-dir)...`;
  try {
    const res = await api("/api/updates/upgrade_libs", { packages: targets });
    if (res.updates) renderUpdatesModal(res.updates);
    if (meta) meta.textContent = `Updated ${targets.join(", ")} cleanly. Restart when convenient.`;
  } catch (err) {
    if (meta) meta.textContent = "Upgrade failed: " + err.message;
  } finally {
    if (allBtn) allBtn.disabled = false;
    if (checkBtn) checkBtn.disabled = false;
  }
}

(async () => {
  const st = await api("/api/init");
  populateState(st);
  if (st.setup) {
    SETUP_STATE = st.setup;
    updateSetupHeaderBadge(st.setup);
  }
  if (st.updates) {
    UPDATES_STATE = st.updates;
    setUpdatesIndicator(Boolean(st.updates.has_updates), st.updates.update_count || 0);
  }
  if (st.active_view?.visible || st.active_profile) applyProfileData(st.active_profile, st.active_view || {}, false);
  else applyZoom(PREFS.zoom, { persist: false, syncNative: true });
  viewReady = true;
  // Remember the effective view even when Auto-Load overrides the previous one.
  savePrefs();
  const saveBtn = document.getElementById("saveDropBtn");
  if (saveBtn) saveBtn.disabled = false;
  if (st.save) await runQuery();
  else renderTable();
  if (st.profile_notice) document.getElementById("statusLine").textContent = st.profile_notice;
  if (st.setup && !st.setup.initialized) {
    openSetupModal(1);
  }
})().catch(err => { document.getElementById("statusLine").textContent = "Startup failed: " + err.message; });
